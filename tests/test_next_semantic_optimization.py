"""Observable S normalization effects, without live model calls or changed policy."""

from copy import deepcopy
from datetime import datetime, timezone
import json

import httpx
import pytest

from temporal_memory_next.adapters.model import HttpModelTransport
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import MemoryView, SourceMessage
from temporal_memory_next.semantic.prompts import PROMPT_VERSION
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


AT = datetime(2026, 11, 24, tzinfo=timezone.utc)


class ReplyTransport:
    def __init__(self, reply):
        self.reply = deepcopy(reply)
        self.requests = []

    def complete(self, **request):
        self.requests.append(deepcopy(request))
        return deepcopy(self.reply)


def source(sid="s1"):
    return SourceMessage(source_id=sid, session_id="s", message_at=AT, known_at=AT,
                         text="Since 2026-11-24 I like Python. I like Go only at work. Target 2026-12-01.")


def assertion():
    return {"quote": source().text, "content": {
        "subject": "I", "relation": "like", "object": "Python", "modality": "preference",
        "context": {"project": "Atlas", "role": "developer"},
    }}


def test_duplicate_output_preserves_raw_reply_warnings_and_original_indices():
    item = assertion()
    duplicate = deepcopy(item)
    duplicate["content"]["context"] = {"role": "developer", "project": "Atlas"}
    other = deepcopy(item)
    other["content"]["object"] = "Go"
    raw = {"assertions": [item, duplicate, other], "warnings": ["model_note"]}
    transport = ReplyTransport(raw)
    batch = RemoteSemanticAdapter(transport).extract(source())
    assert [p.proposal_id for p in batch.proposals] == ["s1:p0", "s1:p2"]
    assert [p.content.object for p in batch.proposals] == ["Python", "Go"]
    assert batch.warnings == ("model_note", "duplicate_assertion:s1:p1:same_as:s1:p0")
    assert transport.reply == raw and len(transport.requests) == 1


@pytest.mark.parametrize("field,value", [
    ("quote", "I like Python."),
    ("explicit_intent", "withdraw"),
    ("content.context", {"project": "Other", "role": "developer"}),
    ("content.condition", {"state": "conditional", "basis": "only at work"}),
    ("content.modality", "plan"),
    ("content.polarity", "negated"),
    ("content.object_type", "language"),
    ("content.time", [{"role": "valid_from", "value": "2026-11-24",
                       "precision": "day", "basis": "2026-11-24"}]),
    ("content.target_time", {"expression": "2026-12-01", "earliest": "2026-12-01"}),
])
def test_normalization_keeps_semantic_and_evidence_differences(field, value):
    first, second = assertion(), assertion()
    if field.startswith("content."):
        second["content"][field.split(".")[1]] = value
    else:
        second[field] = value
    batch = RemoteSemanticAdapter(ReplyTransport({"assertions": [first, second]})).extract(source())
    assert len(batch.proposals) == 2 and batch.warnings == ()
    assert batch.proposals[0] != batch.proposals[1]


def test_repeated_invalid_quote_is_still_rejected_without_a_second_request():
    item = assertion()
    item["quote"] = "absent source fragment"
    transport = ReplyTransport({"assertions": [item, item]})
    with pytest.raises(ValueError, match="extraction_quote_not_in_source"):
        RemoteSemanticAdapter(transport).extract(source())
    assert len(transport.requests) == 1


def test_normalization_does_not_merge_separate_sources_or_bypass_memory_policy(tmp_path):
    item = assertion()
    transport = ReplyTransport({"assertions": [item, item]})
    adapter = RemoteSemanticAdapter(transport)
    store = SQLiteStore(tmp_path / "memory.sqlite3")
    app = WriteApplication(store=store, semantic=adapter, clock=lambda: AT)
    first, second = app.remember(source()), app.remember(source("s2"))
    assert [c.kind for c in first.changes] == ["add"]
    assert [c.kind for c in second.changes] == ["merge"]
    assert len(first.proposals) == len(second.proposals) == 1
    assert len(first.commits) == len(second.commits) == 1
    records = store.snapshot("s")
    assert len(records) == 1 and set(records[0].source_ids) == {"s1", "s2"}
    assert len(store.read_snapshot("s").versions) == 2
    assert store.source("s1") == source() and store.source("s2") == source("s2")
    assert [request["task"] for request in transport.requests] == ["extract", "extract"]


def test_compare_retains_correction_context_and_every_candidate_content():
    proposal = RemoteSemanticAdapter(ReplyTransport({"assertions": [assertion()]})).extract(source()).proposals[0]
    proposal = proposal.model_copy(update={"explicit_intent": "correct", "target_memory_id": "m2",
                                          "raw_text": "Correction: keep Python; withdraw the old claim about Go."})
    candidates = tuple(MemoryView(
        memory_id=f"m{i}", current_version_id=f"v{i}", content=proposal.content,
        source_ids=(f"audit-source-{i}",), version_ids=(f"audit-history-{i}",), recorded_at=AT,
    ) for i in range(4))
    transport = ReplyTransport({"relation": "equivalent", "same_identity": True, "target_memory_id": "m2"})
    adapter = RemoteSemanticAdapter(transport)
    adapter.compare(proposal, candidates)
    request = transport.requests[0]
    inputs = json.loads(request["payload"]["messages"][1]["content"])
    expected_content = {
        "subject": "I", "relation": "like", "object": "Python", "modality": "preference",
        "context": [["project", "Atlas"], ["role", "developer"]],
    }
    assert inputs["proposal"] == {
        "content": expected_content, "raw_text": proposal.raw_text,
        "quote": proposal.evidence.text, "explicit_intent": "correct", "target_memory_id": "m2",
    }
    assert inputs["candidates"] == [{"memory_id": c.memory_id, "content": expected_content}
                                    for c in candidates]
    assert PROMPT_VERSION == adapter.prompt_version
    assert PROMPT_VERSION in request["payload"]["messages"][0]["content"]


def test_http_audit_keeps_original_duplicates_and_prompt_revision(tmp_path):
    reply = {"assertions": [assertion(), assertion()]}
    raw_content = json.dumps(reply, ensure_ascii=False)
    response = {"choices": [{"finish_reason": "stop", "message": {"content": raw_content}}]}
    audit = tmp_path / "audit"
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response))) as client:
        transport = HttpModelTransport(base_url="https://model.invalid/v1", model="offline-fixture",
            api_key="", audit_dir=audit, max_requests=1, max_tokens=1000, client=client)
        result = RemoteSemanticAdapter(transport).extract(source())
    assert len(result.proposals) == 1 and len(result.warnings) == 1
    saved = json.loads((audit / "001-extract.response.txt").read_text(encoding="utf-8"))
    assert saved["choices"][0]["message"]["content"] == raw_content
    request = json.loads((audit / "001-extract.request.json").read_text(encoding="utf-8"))
    assert PROMPT_VERSION in request["messages"][0]["content"]
    assert transport.calls == 1
