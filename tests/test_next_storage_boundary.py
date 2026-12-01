"""Batch 1 acceptance: wire dates, immutable sources and atomic persistence."""

from datetime import date, datetime, timezone
import sqlite3

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.api import create_app
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.memory.models import (
    MemoryChange, MemoryChangeSet, MemoryContent, MemoryProposal, SourceMessage, SourceQuote,
)
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


AT = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)


def source(source_id="s1", session="s", text="我喜欢 Python，也喜欢 Go。"):
    return SourceMessage(source_id=source_id, session_id=session, text=text,
                         message_at=AT, known_at=AT)


def change(src, pid="p1", *, kind="add", target=None, content=None, quote=None):
    proposal = MemoryProposal(
        proposal_id=pid, session_id=src.session_id, source_id=src.source_id,
        content=content or MemoryContent(subject="我", relation="喜欢", object=pid),
        evidence=quote or SourceQuote(source_id=src.source_id, start=0,
                                     end=len(src.text), text=src.text), raw_text=src.text,
    )
    return MemoryChange(kind=kind, session_id=src.session_id, proposal=proposal,
                        target_memory_id=target, reason="test evidence", recorded_at=AT)


def changes(src, *items):
    return MemoryChangeSet(changes=items, source_id=src.source_id, session_id=src.session_id)


@pytest.fixture
def store(tmp_path):
    return SQLiteStore(tmp_path / "boundary.sqlite3")


def test_date_content_round_trips_snapshot_and_versions_after_reopen(store):
    src = source()
    content = MemoryContent(subject="我", relation="居住", object="南京",
                            context=(("project", "星河-01"),), condition="驻场时",
                            modality="plan", polarity="negated",
                            time=TimeAnnotation(observed_at=AT, valid_from=date(2026, 9, 1),
                                                valid_to=date(2026, 10, 31), expression="九月至十月"))
    store.save_source(src)
    result = store.commit(changes(src, change(src, content=content)))
    reopened = SQLiteStore(store.path)
    assert reopened.snapshot("s")[0].content == content
    assert reopened.versions(result.memory_ids[0])[0].content == content
    assert reopened.source(src.source_id) == src


def test_json_round_trip_keeps_domain_invariants():
    raw = '{"subject":"我","relation":"居住","object":"南京","time":{"valid_from":"2026-10-01","valid_to":"2026-09-01"}}'
    with pytest.raises(ValidationError, match="valid_time_reversed"):
        MemoryContent.model_validate_json(raw)


def test_multiple_changes_commit_together_through_memory_port(store):
    src = source()
    store.save_source(src)
    result = MemoryService().apply_change(changes(src, change(src), change(src, "p2")), store)
    assert len(result.memory_ids) == len(result.version_ids) == 2
    assert {r.memory_id for r in store.snapshot("s")} == set(result.memory_ids)
    assert all(len(store.versions(mid)) == 1 for mid in result.memory_ids)


@pytest.mark.parametrize("first_kind", ["add", "correction", "withdraw"])
def test_database_failure_rolls_back_entire_change_set_and_releases_connection(store, first_kind):
    original = source()
    store.save_source(original)
    mid = store.commit(changes(original, change(original))).memory_ids[0]
    before = store.snapshot("s")
    before_versions = store.versions(mid)
    incoming = source("s2")
    store.save_source(incoming)
    # Fail on the second version insert, after the first change has written SQL.
    connection = sqlite3.connect(store.path)
    try:
        connection.execute("""CREATE TRIGGER reject_second BEFORE INSERT ON versions
            WHEN json_extract(NEW.content_json, '$.object') = 'reject'
            BEGIN SELECT RAISE(ABORT, 'injected_second_change_failure'); END""")
        connection.commit()
    finally:
        connection.close()
    first = change(incoming, "accepted", kind=first_kind,
                   target=None if first_kind == "add" else mid)
    with pytest.raises(sqlite3.IntegrityError, match="injected_second_change_failure"):
        store.commit(changes(incoming, first, change(incoming, "reject")))
    assert store.snapshot("s") == before
    assert store.versions(mid) == before_versions
    assert store.source(incoming.source_id) == incoming
    # A subsequent transaction works, with no orphan version from the rollback.
    result = store.commit(changes(incoming, first))
    assert len(result.version_ids) == 1


@pytest.mark.parametrize("kind", ["merge", "correction", "state_change", "withdraw"])
def test_cross_session_target_cannot_be_changed_and_prior_change_rolls_back(store, kind):
    other = source("other-source", "other")
    store.save_source(other)
    mid = store.commit(changes(other, change(other))).memory_ids[0]
    before = store.snapshot("other")
    versions = store.versions(mid)
    incoming = source()
    store.save_source(incoming)
    with pytest.raises(ValueError, match="change_target_not_found"):
        store.commit(changes(incoming, change(incoming),
                             change(incoming, "p2", kind=kind, target=mid)))
    assert store.snapshot("s") == ()
    assert store.snapshot("other") == before
    assert store.versions(mid) == versions


def test_source_must_exist_in_same_session(store):
    other = source(session="other")
    store.save_source(other)
    incoming = source()
    with pytest.raises(ValueError, match="source_must_be_saved_in_change_session"):
        store.commit(changes(incoming, change(incoming)))
    assert store.snapshot("s") == ()


def test_missing_source_and_target_do_not_create_memories(store):
    src = source()
    with pytest.raises(ValueError, match="source_must_be_saved_in_change_session"):
        store.commit(changes(src, change(src)))
    store.save_source(src)
    with pytest.raises(ValueError, match="change_target_not_found"):
        store.commit(changes(src, change(src), change(src, "p2", kind="merge", target="absent")))
    assert store.snapshot("s") == ()


@pytest.mark.parametrize("mismatch", ["set_source", "set_session", "change_session", "proposal_session"])
def test_change_set_owns_internal_scope_consistency(mismatch):
    src = source()
    item = change(src)
    payload = dict(changes=(item,), source_id=src.source_id, session_id=src.session_id)
    if mismatch == "set_source":
        payload["source_id"] = "other"
    elif mismatch == "set_session":
        payload["session_id"] = "other"
    else:
        fields = {name: getattr(item, name) for name in type(item).model_fields}
        if mismatch == "change_session":
            fields["session_id"] = "other"
        else:
            fields["proposal"] = MemoryProposal(**{
                name: ("other" if name == "session_id" else getattr(item.proposal, name))
                for name in type(item.proposal).model_fields
            })
        payload["changes"] = (MemoryChange(**fields),)
    with pytest.raises(ValidationError, match="change_set_scope_mismatch"):
        MemoryChangeSet(**payload)


def test_bad_quote_rolls_back_changes_but_keeps_original_source(store):
    src = source()
    store.save_source(src)
    bad_quote = SourceQuote(source_id=src.source_id, start=0, end=2, text="假的")
    with pytest.raises(ValueError, match="evidence_quote_does_not_match_source"):
        store.commit(changes(src, change(src), change(src, "p2", quote=bad_quote)))
    assert store.snapshot("s") == ()
    assert store.source(src.source_id) == src


@pytest.mark.parametrize("replacement", [source(text="另一条原文"), source(session="other")])
def test_source_identity_is_immutable(store, replacement):
    original = source()
    store.save_source(original)
    store.save_source(original)
    with pytest.raises(ValueError, match="source_identity_conflict"):
        store.save_source(replacement)
    assert store.source(original.source_id) == original


def test_stage_success_follows_durable_source_and_commit(store):
    src = source(text="我喜欢 Python")
    seen = []

    def on_stage(stage, status, ids, **details):
        if stage == "source" and status == "completed":
            assert store.source(ids[0]) == src
        if stage == "commit" and status == "completed":
            assert {r.memory_id for r in SQLiteStore(store.path).snapshot("s")} == set(ids)
        seen.append((stage, status))

    WriteApplication(store=store, semantic=MockSemanticAdapter()).remember(src, on_stage=on_stage)
    assert seen[0] == ("source", "started") and seen[-1] == ("commit", "completed")
    seen.clear()
    with pytest.raises(StageFailure, match="source_identity_conflict") as failure:
        WriteApplication(store=store, semantic=MockSemanticAdapter()).remember(
            source(text="原文不同"), on_stage=on_stage)
    assert isinstance(failure.value.__cause__, ValueError)
    assert seen == [("source", "started"), ("source", "failed")]


def test_model_work_is_outside_write_transactions(store):
    class LockCheckingSemantic(MockSemanticAdapter):
        calls = []

        def check_lock(self, stage):
            connection = sqlite3.connect(store.path, timeout=0)
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.rollback()
                self.calls.append(stage)
            finally:
                connection.close()

        def extract(self, source):
            self.check_lock("extract")
            return super().extract(source)

        def compare(self, proposal, candidates):
            self.check_lock("compare")
            return super().compare(proposal, candidates)

    semantic = LockCheckingSemantic()
    writer = WriteApplication(store=store, semantic=semantic)
    writer.remember(source(text="我喜欢 Python"))
    assert semantic.calls == ["extract"]  # empty candidates need no comparison
    writer.remember(source("s2", text="我喜欢 Go"))
    assert semantic.calls == ["extract", "extract", "compare"]


def test_failed_commit_does_not_emit_completed_commit(store):
    src = source(text="我喜欢 Python")
    connection = sqlite3.connect(store.path)
    try:
        connection.execute("""CREATE TRIGGER reject_version BEFORE INSERT ON versions
            BEGIN SELECT RAISE(ABORT, 'commit_failure'); END""")
        connection.commit()
    finally:
        connection.close()
    events = []
    with pytest.raises(StageFailure, match="commit_failure") as failure:
        WriteApplication(store=store, semantic=MockSemanticAdapter()).remember(
            src, on_stage=lambda stage, status, ids, **details: events.append((stage, status)))
    assert isinstance(failure.value.__cause__, sqlite3.IntegrityError)
    assert ("source", "completed") in events
    assert ("commit", "completed") not in events
    assert events[-1] == ("commit", "failed")
    assert store.source(src.source_id) == src
    assert store.snapshot("s") == ()


@pytest.mark.parametrize("stamp", ["2026-11-01T12:00:00Z", "2026-11-01T20:00:00+08:00"])
def test_http_iso_timestamps_work_for_write_and_query(tmp_path, stamp):
    path = tmp_path / "http.sqlite3"
    with TestClient(create_app(path)) as client:
        response = client.post("/api/rebuild/sessions/s/messages", json={
            "source_id": "http-source", "text": "我喜欢 Python",
            "message_at": stamp, "known_at": stamp,
        })
        assert response.status_code == 200, response.text
        persisted = SQLiteStore(path).source("http-source")
        assert persisted.message_at == persisted.known_at == AT
        query = client.post("/api/rebuild/sessions/s/queries", json={
            "question": "我喜欢哪些编程语言", "reference_at": stamp, "known_as_of": stamp,
        })
        assert query.status_code == 200, query.text
        # Endpoint acceptance is tested here; historical eligibility is a later batch.


@pytest.mark.parametrize("field", ["message_at", "known_at", "reference_at", "known_as_of"])
@pytest.mark.parametrize("invalid", ["2026-11-01T12:00:00", "2026-02-30T12:00:00Z", 1793534400, True])
def test_http_rejects_invalid_timestamps_before_use_case(tmp_path, field, invalid):
    path = tmp_path / "invalid.sqlite3"
    is_write = field in ("message_at", "known_at")
    payload = {"text": "我喜欢 Python"} if is_write else {"question": "我喜欢什么"}
    payload[field] = invalid
    endpoint = "messages" if is_write else "queries"
    with TestClient(create_app(path)) as client:
        response = client.post(f"/api/rebuild/sessions/s/{endpoint}", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_invalid"
    assert any(error["location"][-1] == field for error in response.json()["issues"])
    assert SQLiteStore(path).snapshot("s") == ()
    assert not path.with_name("events.jsonl").exists()


@pytest.mark.parametrize("payload", [{"text": 123}, {"text": "原文", "extra": True}])
def test_http_other_fields_remain_strict(tmp_path, payload):
    with TestClient(create_app(tmp_path / "strict.sqlite3")) as client:
        assert client.post("/api/rebuild/sessions/s/messages", json=payload).status_code == 422
