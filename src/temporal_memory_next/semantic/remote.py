"""Execute semantic tasks; normalize model outputs without deciding memory policy."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from itertools import zip_longest
from typing import TYPE_CHECKING, TypeVar

from pydantic import BaseModel

from temporal_memory_next.memory.conditions import Conditional, Unconditional
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, MemoryView, SourceMessage, SourceQuote
from temporal_memory_next.memory.subject_aliases import SELF_ALIAS, _SELF_RELATIONS
from .answer_size import answer_version_handles, build_answer_payload, compact_content
from .contracts import AnswerContext, AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed, QueryBinding
# Keep the established schema imports available to callers and the contract exporter.
from .model_io import (ExtractedAssertion, ExtractionResponse, ModelContent, ModelQuery,
                       ModelTargetTime, ModelTimeClaim)
from .prompts import PROMPT_VERSION, TASK_INSTRUCTIONS, build_messages

if TYPE_CHECKING:
    from temporal_memory_next.adapters.model import RemoteModelTransport


Output = TypeVar("Output", bound=BaseModel)
_BIND_SOURCE_TEXT_CHARS = 24_000
_SENTENCE_ENDS = "。！？；\n"
_BIND_HANDLE_ALPHABET = "abcdefghjkmnpqrstuvwxyz"


def _bind_handle(version_id: str, used: set[str]) -> str:
    """Derive a short letter code, extending it if the request already uses that ID."""
    value = int.from_bytes(hashlib.sha256(version_id.encode("utf-8")).digest()[:8], "big")
    base = len(_BIND_HANDLE_ALPHABET)
    chars = []
    for _ in range(10):
        value, rem = divmod(value, base)
        chars.append(_BIND_HANDLE_ALPHABET[rem])
    for width in range(4, len(chars) + 1):
        handle = "c_" + "".join(chars[:width])
        if handle not in used:
            return handle
    tag = "c_" + "".join(chars)
    extra = 0
    while True:
        n, tail = extra, []
        while True:
            n, rem = divmod(n, base)
            tail.append(_BIND_HANDLE_ALPHABET[rem])
            if not n:
                break
        handle = tag + "".join(reversed(tail))
        if handle not in used:
            return handle
        extra += 1


def _is_self_alias_record(record: MemoryView, alias_names: set[str]) -> bool:
    content = record.content
    if content.relation == SELF_ALIAS:
        return True
    return content.subject == "我" and content.relation in _SELF_RELATIONS and content.object in alias_names


def _expand_quote_to_bases(source_text: str, start: int, end: int,
                           content: ModelContent) -> tuple[int, int, str, bool]:
    quote = source_text[start:end]
    bases = []
    if isinstance(content.condition, (Unconditional, Conditional)):
        bases.append(content.condition.basis)
    if content.target_time is not None:
        bases.append(content.target_time.expression)
    bases.extend(claim.basis for claim in content.time or () if claim.role == "observed")

    span_start, span_end = start, end
    for basis in dict.fromkeys(bases):
        if basis in quote:
            continue
        # The nearest occurrence either ends on the left, or is the first
        # one that touches, overlaps, or follows the span.
        width = len(basis)
        left = source_text.rfind(basis, 0, span_start)
        right = source_text.find(basis, max(0, span_start - width))
        positions = [pos for pos in (left, right) if pos >= 0]
        if positions:
            nearest = min(positions, key=lambda pos: (max(0, pos - span_end, span_start - (pos + width)), pos))
            span_start = min(span_start, nearest)
            span_end = max(span_end, nearest + width)

    if (span_start, span_end) == (start, end):
        return start, end, quote, False
    # Preserve qualifiers immediately before or after the recovered wording.
    while span_start > 0 and source_text[span_start - 1] not in _SENTENCE_ENDS:
        span_start -= 1
    while (span_end < len(source_text) and source_text[span_end - 1] not in _SENTENCE_ENDS
           and source_text[span_end] != "\n"):
        span_end += 1
    return span_start, span_end, source_text[span_start:span_end], True


def _bind_sources(source_map, primary_lists, alias_lists):
    # Offer each candidate's first source before spending the budget on later sources.
    ordered_sids = dict.fromkeys(
        sid for group in (primary_lists, alias_lists)
        for layer in zip_longest(*group) for sid in layer if sid is not None
    )
    remaining = _BIND_SOURCE_TEXT_CHARS
    rows = []
    for sid in ordered_sids:
        source = source_map[sid]
        entry = {"source_id": sid, "message_at": source.message_at.isoformat()}
        if len(source.text) <= remaining:
            entry["text"] = source.text
            remaining -= len(source.text)
        rows.append(entry)
    return rows


class RemoteSemanticAdapter:
    """Validate model contracts once; bind source identifiers locally."""

    protocol = "next-semantic-v4"
    prompt_version = PROMPT_VERSION

    def __init__(self, transport: RemoteModelTransport):
        self.transport = transport

    @property
    def _compact_wire(self) -> bool:
        return self.protocol != "next-semantic-v3"

    def _content_input(self, content: MemoryContent) -> dict:
        return compact_content(content) if self._compact_wire else content.model_dump(mode="json")

    @property
    def reserved_answer_tokens(self) -> int:
        return getattr(self.transport, "max_tokens", 4096)

    def _task(self, task: str, model: type[Output], inputs: dict) -> Output:
        messages = build_messages(self.protocol, task, model.model_json_schema(), inputs,
                                  prompt_version=self.prompt_version)
        raw = self.transport.complete(task=task, payload={"messages": messages})
        if task == "interpret" and isinstance(raw, dict) and isinstance(raw.get("context"), dict):
            context = {key: value for key, value in raw["context"].items()
                       if value is not None and (not isinstance(value, str) or value.strip())}
            raw = {**raw, "context": context}
        return model.model_validate_json(json.dumps(raw, ensure_ascii=False))

    def extract(self, source: SourceMessage, *, context_sources: tuple[SourceMessage, ...] = ()) -> MemoryProposalBatch:
        inputs = {"text": source.text, "message_at": source.message_at.isoformat()}
        if context_sources:
            inputs["recent_context"] = [
                {"source_id": s.source_id, "message_at": s.message_at.isoformat(), "text": s.text}
                for s in context_sources
            ]
        response = self._task("extract", ExtractionResponse, inputs)
        proposals, warnings, seen = [], list(response.warnings), {}
        for index, assertion in enumerate(response.assertions):
            # Deduplicate identical model output, not memory identity or synonyms.
            key = json.dumps(assertion.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
            if key in seen:
                warnings.append(f"duplicate_assertion:{source.source_id}:p{index}:same_as:{source.source_id}:p{seen[key]}")
                continue
            start = source.text.find(assertion.quote)
            if start < 0:
                raise ValueError("extraction_quote_not_in_source")
            span_start, span_end, quote, expanded = _expand_quote_to_bases(
                source.text, start, start + len(assertion.quote), assertion.content)
            if expanded:
                warnings.append(f"{source.source_id}:p{index}:quote_expanded_to_basis")
            try:
                content = assertion.content.to_content(quote=quote, reference_at=source.message_at)
            except ValueError as exc:
                if str(exc) != "target_time_expression_not_in_source" or assertion.content.target_time is None:
                    raise
                warnings.append(f"{source.source_id}:p{index}:target_time_expression_ungrounded")
                without_target = assertion.content.model_copy(update={"target_time": None})
                content = without_target.to_content(quote=quote, reference_at=source.message_at)
            warnings.extend(f"{source.source_id}:p{index}:{warning}" for warning in content.time.warnings)
            proposals.append(MemoryProposal(
                proposal_id=f"{source.source_id}:p{index}", session_id=source.session_id,
                content=content,
                source_id=source.source_id, raw_text=source.text,
                evidence=SourceQuote(source_id=source.source_id, start=span_start, end=span_end, text=quote),
                explicit_intent=assertion.explicit_intent,
                target_version_id=assertion.target_version_id,
            ))
            seen[key] = index
        return MemoryProposalBatch(proposals=tuple(proposals), warnings=tuple(warnings))

    def compare(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> ComparisonResult:
        compare_segments = proposal.target_version_id is not None or any(r.status == "superseded" for r in candidates)
        rows = []
        for item in candidates:
            row = {"memory_id": item.memory_id, "content": self._content_input(item.content)}
            if compare_segments:
                row.update(version_id=item.current_version_id, segment_status=item.status)
            rows.append(row)
        proposed = {"content": self._content_input(proposal.content),
                    "raw_text": proposal.raw_text, "quote": proposal.evidence.text}
        for key in ("explicit_intent", "target_memory_id"):
            value = getattr(proposal, key)
            if value is not None or not self._compact_wire:
                proposed[key] = value
        if proposal.target_version_id is not None:
            proposed["target_version_id"] = proposal.target_version_id
        return self._task("compare", ComparisonResult, {"proposal": proposed, "candidates": rows})

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed:
        response = self._task("interpret", ModelQuery, {"question": question, "reference_at": reference_at.isoformat()})
        return response.to_need(reference_at=reference_at, question=question)

    def bind(self, question: str, need: QueryNeed, candidates: tuple[MemoryView, ...], *,
             sources: tuple[SourceMessage, ...] = (), subject_aliases=()) -> QueryBinding:
        source_map = {s.source_id: s for s in sources}
        primary_lists, alias_lists = [], []
        alias_names = set(subject_aliases)
        skip_alias_sources = self._compact_wire and bool(alias_names) and need.relation not in _SELF_RELATIONS
        defer_v3_aliases = not self._compact_wire and bool(alias_names) and need.relation != SELF_ALIAS
        rows = []
        for record in candidates:
            row = {"version_id": record.current_version_id, "content": self._content_input(record.content)}
            if sources and not (skip_alias_sources and _is_self_alias_record(record, alias_names)):
                ids = record.supporting_source_ids
                row["source_ids"] = list(ids)
                group = alias_lists if defer_v3_aliases and record.content.relation == SELF_ALIAS else primary_lists
                group.append([sid for sid in ids if sid in source_map])
            rows.append(row)
        handle_to_version = {}
        if self._compact_wire:
            # Raw version IDs from recorded replies and all source IDs on the wire
            # must stay distinguishable from candidate handles, even on later rows.
            used_handles = {row["version_id"] for row in rows}
            used_handles.update(sid for row in rows for sid in row.get("source_ids", ()))
            for row in rows:
                version_id = row["version_id"]
                handle = _bind_handle(version_id, used_handles)
                used_handles.add(handle)
                handle_to_version[handle] = version_id
                row["version_id"] = handle
        inputs = {"question": question, "need": need.model_dump(mode="json"), "candidates": rows}
        if subject_aliases:
            inputs["subject_aliases"] = {"我": list(subject_aliases)}
        if sources:
            source_rows = _bind_sources(source_map, primary_lists, alias_lists)
            if source_rows or not self._compact_wire:
                inputs["sources"] = source_rows
        binding = self._task("bind", QueryBinding, inputs)
        if not self._compact_wire:
            return binding

        def resolve(ids):
            return tuple(handle_to_version.get(vid, vid) for vid in ids)

        return binding.model_copy(update={
            "direct_version_ids": resolve(binding.direct_version_ids),
            "paths": tuple(path.model_copy(update={"version_ids": resolve(path.version_ids)}) for path in binding.paths),
        })

    def answer(self, question: str, context: AnswerContext, *, sources: tuple[SourceMessage, ...] = (),
               subject_aliases=(), pending_clarifications=()) -> AnswerDraft:
        payload = build_answer_payload(question, context, sources=sources, subject_aliases=subject_aliases,
                                       pending_clarifications=pending_clarifications, compact=self._compact_wire)
        draft = self._task("answer", AnswerDraft, payload)
        if not self._compact_wire:
            return draft
        _, handle_to_version = answer_version_handles(context)
        return draft.model_copy(update={
            "version_citations": tuple(handle_to_version.get(vid, vid) for vid in draft.version_citations),
        })
