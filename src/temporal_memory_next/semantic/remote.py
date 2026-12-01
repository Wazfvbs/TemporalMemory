"""Execute semantic tasks; normalize model outputs without deciding memory policy."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, TypeVar

from pydantic import BaseModel

from temporal_memory_next.memory.models import MemoryProposal, MemoryView, SourceMessage, SourceQuote
from .contracts import AnswerContext, AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed, QueryBinding
# Keep the established schema imports available to callers and the contract exporter.
from .model_io import (ExtractedAssertion, ExtractionResponse, ModelContent, ModelQuery,
                       ModelTargetTime, ModelTimeClaim)
from .prompts import PROMPT_VERSION, TASK_INSTRUCTIONS, build_messages

if TYPE_CHECKING:
    from temporal_memory_next.adapters.model import RemoteModelTransport


Output = TypeVar("Output", bound=BaseModel)


class RemoteSemanticAdapter:
    """Validate model contracts once; bind source identifiers locally."""

    protocol = "next-semantic-v3"
    prompt_version = PROMPT_VERSION

    def __init__(self, transport: RemoteModelTransport):
        self.transport = transport

    def _task(self, task: str, model: type[Output], inputs: dict) -> Output:
        messages = build_messages(self.protocol, task, model.model_json_schema(), inputs)
        raw = self.transport.complete(task=task, payload={"messages": messages})
        return model.model_validate_json(json.dumps(raw, ensure_ascii=False))

    def extract(self, source: SourceMessage) -> MemoryProposalBatch:
        response = self._task("extract", ExtractionResponse, {
            "text": source.text, "message_at": source.message_at.isoformat(),
        })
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
            proposals.append(MemoryProposal(
                proposal_id=f"{source.source_id}:p{index}", session_id=source.session_id,
                content=assertion.content.to_content(quote=assertion.quote, reference_at=source.message_at),
                source_id=source.source_id, raw_text=source.text,
                evidence=SourceQuote(source_id=source.source_id, start=start,
                                     end=start + len(assertion.quote), text=assertion.quote),
                explicit_intent=assertion.explicit_intent, historical_target=assertion.historical_target,
            ))
            seen[key] = index
        return MemoryProposalBatch(proposals=tuple(proposals), warnings=tuple(warnings))

    def compare(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> ComparisonResult:
        history = proposal.historical_target is not None or (
            proposal.explicit_intent == "correct" and any(item.status == "superseded" for item in candidates))
        rows = [{"memory_id": item.memory_id, "content": item.content.model_dump(mode="json")} for item in candidates]
        if history:
            for row, item in zip(rows, candidates):
                row.update(version_id=item.current_version_id, status=item.status)
        return self._task("compare", ComparisonResult, {
            "proposal": {
                "content": proposal.content.model_dump(mode="json"),
                "raw_text": proposal.raw_text,
                "quote": proposal.evidence.text,
                "explicit_intent": proposal.explicit_intent,
                "target_memory_id": proposal.target_memory_id,
                **({"historical_target": proposal.historical_target.model_dump()} if proposal.historical_target else {}),
            },
            "candidates": rows,
        })

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed:
        return self._task("interpret", ModelQuery, {"question": question, "reference_at": reference_at.isoformat()}).to_need(reference_at=reference_at)

    def bind(self, question: str, need: QueryNeed, candidates: tuple[MemoryView, ...]) -> QueryBinding:
        return self._task("bind", QueryBinding, {
            "question": question, "need": need.model_dump(mode="json"),
            "candidates": [{"version_id": r.current_version_id, "content": r.content.model_dump(mode="json")}
                           for r in candidates],
        })

    def answer(self, question: str, context: AnswerContext) -> AnswerDraft:
        return self._task("answer", AnswerDraft, {"question": question,
                         "context": context.model_dump(mode="json")})
