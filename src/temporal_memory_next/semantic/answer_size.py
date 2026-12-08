"""Conservative preflight for the byte-tokenized chat models used by the workbench."""

import json
from functools import lru_cache

from temporal_memory_next.memory.models import SourceMessage
from .contracts import AnswerContext, AnswerDraft
from .prompts import build_messages


def build_answer_payload(question: str, context: AnswerContext, *, sources: tuple[SourceMessage, ...] = (),
                         subject_aliases=(), pending_clarifications=()) -> dict:
    """Serialize a page once per request, sharing full-source quotes by source ID."""
    data = context.model_dump(mode="json")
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
    for group in ("facts", "witnesses"):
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
                                   pending_clarifications=pending_clarifications)
    user_text = json.dumps(payload, ensure_ascii=False)
    return _answer_envelope_bytes(protocol, prompt_version) + len(user_text.encode("utf-8"))
