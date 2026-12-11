"""Conservative preflight for the byte-tokenized chat models used by the workbench."""

from functools import lru_cache

from temporal_memory_next.memory.models import MemoryContent, SourceMessage
from .contracts import AnswerContext, AnswerDraft
from .prompts import build_messages, encode_json


def compact_content(content: MemoryContent, *, keep_modality_polarity: bool = False) -> dict:
    """Project a claim using the implicit defaults declared in the wire prompt."""
    # Pydantic applies both exclusions recursively to conditions, time claims and target dates.
    data = content.model_dump(mode="json", exclude_defaults=True, exclude_none=True)
    if not content.object_type:
        data.pop("object_type", None)
    if keep_modality_polarity:
        data["modality"] = content.modality
        data["polarity"] = content.polarity
    return data


def answer_version_handles(context: AnswerContext) -> tuple[dict[str, str], dict[str, str]]:
    """Map answer facts and witnesses to deterministic short citation handles."""
    version_to_handle: dict[str, str] = {}
    handle_to_version: dict[str, str] = {}
    for prefix, records in (("f", context.facts), ("w", context.witnesses)):
        for index, record in enumerate(records, 1):
            handle = f"{prefix}{index}"
            handle_to_version[handle] = record.current_version_id
            version_to_handle.setdefault(record.current_version_id, handle)
    return version_to_handle, handle_to_version


def build_answer_payload(question: str, context: AnswerContext, *, sources: tuple[SourceMessage, ...] = (),
                         subject_aliases=(), pending_clarifications=(), compact: bool = True) -> dict:
    """Serialize a page once per request, sharing full-source quotes by source ID."""
    groups = ("facts", "witnesses")
    exclude = {group: {"__all__": {"content", "version_ids"}} for group in groups} if compact else None
    data = context.model_dump(mode="json", exclude=exclude)
    if compact:
        version_to_handle, _ = answer_version_handles(context)
        for group, prefix in (("facts", "f"), ("witnesses", "w")):
            for index, (row, record) in enumerate(zip(data[group], getattr(context, group)), 1):
                row["current_version_id"] = f"{prefix}{index}"
                row["content"] = compact_content(record.content, keep_modality_polarity=True)
                if record.direct_support is not None:
                    del row["source_ids"]
        for qualification in data["qualifications"]:
            vid = qualification["version_id"]
            qualification["version_id"] = version_to_handle.get(vid, vid)
        for path in data["paths"]:
            path["version_ids"] = [version_to_handle.get(vid, vid) for vid in path["version_ids"]]
    payload = {"question": question, "context": data}
    if subject_aliases:
        payload["subject_aliases"] = {"我": list(subject_aliases)}
    if pending_clarifications:
        payload["pending_clarifications"] = list(pending_clarifications)
    source_map = {source.source_id: source for source in sources}
    if not source_map:
        return payload

    payload["sources"] = [
        {"source_id": sid, "message_at": source.message_at.isoformat(),
         "known_at": source.known_at.isoformat(), "text": source.text}
        for sid, source in sorted(source_map.items())
    ]
    for group in groups:
        for row in data[group]:
            for support in row["direct_support"] or ():
                quote = support["quote"]
                if quote is None:
                    continue
                source = source_map.get(quote["source_id"])
                if source is not None and quote["text"] == source.text:
                    del quote["text"]
    return payload


@lru_cache(maxsize=8)
def _answer_envelope_bytes(protocol, prompt_version):
    # build_messages uses the same system/schema text as the actual answer request.
    messages = build_messages(protocol, "answer", AnswerDraft.model_json_schema(), {}, prompt_version=prompt_version)
    # Reserve framing for the system/user roles, assistant prefix and separators.
    return len(messages[0]["content"].encode("utf-8")) + 128


def answer_input_token_bound(question, context, protocol, prompt_version=None, *, sources=(),
                             subject_aliases=(), pending_clarifications=()):
    payload = build_answer_payload(question, context, sources=sources, subject_aliases=subject_aliases,
                                   pending_clarifications=pending_clarifications, compact=protocol != "next-semantic-v3")
    user_text = encode_json(payload)
    return _answer_envelope_bytes(protocol, prompt_version) + len(user_text.encode("utf-8"))
