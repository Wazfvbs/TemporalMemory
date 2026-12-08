"""Message-level write, snapshot and recovery behavior."""

from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.adapters.observation import ObservationRecorder, ObservedCalls
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.api import create_app
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import ComparisonResult, SourceMessage
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


class InvalidSecondQuote(MockSemanticAdapter):
    """Inject an invalid reference at the I.commit boundary of a parsed proposal."""
    def extract(self, source):
        batch = super().extract(source)
        first, second = batch.proposals
        bad = second.evidence.model_copy(update={"text": "absent from source"})
        return batch.model_copy(update={"proposals": (first, second.model_copy(update={"evidence": bad}))})


class InvalidExtraction:
    """Make the second assertion structurally invalid in the very first S response."""
    def complete(self, *, task, payload):
        assert task == "extract"
        return {"assertions": [{"content": {"subject": "我", "relation": "喜欢", "object": "Python"},
                                "quote": "Python"}, {"quote": "Go"}]}


@pytest.mark.parametrize("stage", ["commit", "semantic"])
def test_f16_partial_and_unparsed_message_persist_exactly_once(tmp_path, stage):
    path = tmp_path / "memory.sqlite3"
    semantic = InvalidSecondQuote() if stage == "commit" else RemoteSemanticAdapter(InvalidExtraction())
    body = {"source_id": "sent", "text": "我喜欢 Python、Go"}
    route = "/api/rebuild/sessions/s/messages"
    key = {"Idempotency-Key": "same-message"}
    with TestClient(create_app(path, semantic=semantic)) as client:
        reply = client.post(route, json=body, headers=key)
        assert reply.status_code == 200
        run = reply.json()
        assert run["run_state"] == "failed" and run["error"]["stage"] == stage
        result = run["result"]
        assert result["source_saved"] is True
        assert result["status"] == ("partial" if stage == "commit" else "incomplete")
        if stage == "commit":
            assert [(p["proposal_id"], p["status"]) for p in result["proposal_progress"]] == [
                ("sent:p0", "committed"), ("sent:p1", "failed")]
            assert run["error"]["proposal_id"] == "sent:p1"
            assert [(e["proposal_id"], e["status"]) for e in run["events"] if e["stage"] == "commit"] == [
                ("sent:p0", "started"), ("sent:p0", "completed"),
                ("sent:p1", "started"), ("sent:p1", "failed")]
        else:
            assert not result["proposal_progress"] and not result["commits"]
            assert not any(e["stage"] == "commit" for e in run["events"])

    with TestClient(create_app(path)) as reopened:
        assert reopened.get("/api/rebuild/runs/" + run["run_id"]).json() == run
        assert reopened.post(route, json=body, headers=key).json() == run
        assert reopened.get("/api/rebuild/sessions/s/sources/sent").status_code == 200
    snapshot = SQLiteStore(path).read_snapshot("s")
    assert [s.text for s in snapshot.sources] == [body["text"]]
    assert [v.content.object for v in snapshot.versions] == (["Python"] if stage == "commit" else [])


def test_remember_reuses_snapshot_until_a_version_commits(tmp_path, monkeypatch):
    class Semantic(MockSemanticAdapter):
        def compare(self, proposal, candidates):
            return ComparisonResult(relation="uncertain" if proposal.content.object == "Rust" else "new")

    store = SQLiteStore(tmp_path / "message.db")
    read_snapshot = store.read_snapshot
    reads = []

    def record_snapshot(session):
        snapshot = read_snapshot(session)
        reads.append(len(snapshot.versions))
        return snapshot

    monkeypatch.setattr(store, "read_snapshot", record_snapshot)
    at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    source = SourceMessage(source_id="message", session_id="s", text="我喜欢 Python、Python、Rust、Rust、Go、Go",
                           message_at=at, known_at=at)
    app = WriteApplication(store=store, semantic=Semantic())
    initial = app.remember(source)
    assert [p.status for p in initial.proposal_progress] == [
        "committed", "already_supported", "needs_clarification", "needs_clarification",
        "committed", "already_supported",
    ]
    assert reads == [0, 1, 2]

    reads.clear()
    replay = app.remember(source)
    assert not replay.commits and len(replay.deferred) == 2
    assert [p.status for p in replay.proposal_progress] == [
        "already_supported", "already_supported", "needs_clarification", "needs_clarification",
        "already_supported", "already_supported",
    ]
    assert reads == [2]


def test_observed_remote_extract_reads_three_prior_sources_and_reuses_snapshot(tmp_path, monkeypatch):
    at = datetime(2025, 1, 7, tzinfo=timezone.utc)

    def message(sid, text, *, known=0, sent=0, session="s"):
        return SourceMessage(source_id=sid, session_id=session, text=text,
                             message_at=at + timedelta(days=sent), known_at=at + timedelta(days=known))

    store = SQLiteStore(tmp_path / "message.sqlite3")
    read_snapshot = Mock(wraps=store.read_snapshot)
    monkeypatch.setattr(store, "read_snapshot", read_snapshot)
    inputs = []
    first = message("first", "我记录了体重。", known=-5, sent=-5)
    current = message("current", "我在里面记录了饮食。")
    replies = iter((("体重", first.text), ("饮食", current.text), ("饮食", current.text)))

    class Transport:
        def complete(self, *, task, payload):
            if task == "compare":
                return {"relation": "new"}
            assert task == "extract"
            data = json.loads(payload["messages"][1]["content"])
            inputs.append(data)
            # The snapshot precedes extraction and also serves the first proposal.
            assert read_snapshot.call_count == len(inputs)
            obj, quote = next(replies)
            return {"assertions": [{"quote": quote, "content": {
                "subject": "我", "relation": "记录", "object": obj}}]}

    semantic = ObservedCalls(ObservationRecorder(tmp_path / "observation"),
                             RemoteSemanticAdapter(Transport()), "S", ("extract",))
    writer = WriteApplication(store=store, semantic=semantic, clock=lambda: at)
    assert len(writer.remember(first).commits) == 1
    assert inputs == [{"text": first.text, "message_at": first.message_at.isoformat()}]

    tied_a = message("tie-a", "医生建议关注饮食。", sent=-2)
    tied_b = message("tie-b", "我准备了饮食日志。", sent=-2)
    last = message("last", "我开始填写这份日志。", sent=-1)
    for prior in (
        tied_b, last, message("older-known", "较早获知。", known=-1, sent=1), tied_a,
        message("older-message", "较早记录。", sent=-3),
        message("future", "截止时尚未获知。", known=1), message("other", "另一会话。", session="other"),
    ):
        store.save_source(prior)
    result = writer.remember(current)
    assert len(result.commits) == 1 and read_snapshot.call_count == 2
    assert inputs[1] == {"text": current.text, "message_at": current.message_at.isoformat(),
                         "recent_context": [
                             {"source_id": s.source_id, "message_at": s.message_at.isoformat(), "text": s.text}
                             for s in (tied_a, tied_b, last)]}

    with pytest.raises(StageFailure, match="extraction_quote_not_in_source") as failure:
        writer.remember(message("follow-up", "我还在继续。"))
    assert inputs[2]["recent_context"][-1]["text"] == current.text
    assert failure.value.error.stage == "semantic" and not failure.value.result.commits
