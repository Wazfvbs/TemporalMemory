"""A committed user decision survives dropped receipts, races and process restarts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from hashlib import sha256
import sqlite3
from threading import Barrier, Event, current_thread

import pytest
from fastapi.testclient import TestClient
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.api import create_app
from temporal_memory_next.application.clarifications import ClarificationApplication
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.runs import ResolveCommand
from temporal_memory_next.memory.clarifications import Clarification, Resolution
from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryProposal, SourceQuote
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


class FixedInputs(MockSemanticAdapter):
    """Use a correction with known content but deliberately leave its target unbound."""

    def extract(self, source):
        obj = source.text.split()[-1]
        proposal = MemoryProposal(
            proposal_id=f"p-{source.source_id}", session_id=source.session_id, source_id=source.source_id,
            explicit_intent="correct" if source.text.startswith("correct") else None,
            content=MemoryContent(subject="speaker", relation="residence", object=obj),
            evidence=SourceQuote(source_id=source.source_id, start=0, end=len(source.text), text=source.text),
            raw_text=source.text,
        )
        return MemoryProposalBatch(proposals=(proposal,))

    def compare(self, proposal, candidates):
        return ComparisonResult(relation="uncertain")


BASE = "/api/rebuild/sessions/one"
ITEMS = BASE + "/clarifications"
RESOLVE = ITEMS + "/p-repair/resolve"
SOURCE_KNOWN_AT = "2021-01-01T00:00:00+00:00"
BEFORE_CONFIRMATION = "2022-01-01T00:00:00+00:00"


def write(client, source_id, text):
    response = client.post(BASE + "/messages", json={"source_id": source_id, "text": text,
                                                     "known_at": SOURCE_KNOWN_AT, "message_at": SOURCE_KNOWN_AT})
    assert response.status_code == 200
    result = response.json()["result"]
    assert result is not None, response.json()
    return result


def prepare(client):
    assert write(client, "first", "live A")["status"] == "completed"
    assert write(client, "repair", "correct to B")["status"] == "needs_clarification"
    item, = client.get(ITEMS).json()["clarifications"]
    assert item["status"] == "pending"
    assert item["deferred"]["proposal"]["evidence"]["text"] == "correct to B"
    target, = item["candidates"]
    return {"action": "confirm", "target_memory_id": target["memory_id"],
            "target_version_id": target["version_id"], "expected_version_id": target["expected_version_id"]}


def resolve(client, payload, key="decision"):
    return client.post(RESOLVE, json=payload, headers={"Idempotency-Key": key})


def test_confirm_is_durable_causal_and_idempotent(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        response = resolve(client, choice)
        assert response.status_code == 200, response.text
        run = response.json()
        assert (run["kind"], run["run_protocol"], run["run_state"]) == ("resolve", "next-runs-v3", "completed"), run
        resolution = run["result"]
        assert resolution["status"] == "confirmed" and len(resolution["committed_version_ids"]) == 1
        current, = client.get(BASE + "/memories").json()["records"]
        prior, = client.get(BASE + "/memories", params={"known_as_of": BEFORE_CONFIRMATION}).json()["records"]
        assert (prior["content"]["object"], current["content"]["object"]) == ("A", "B")
        assert resolution["resolution_source_id"] in current["source_ids"]
        assert current["direct_support"][0]["source_id"] == "repair"
        events = run["events"]
        assert all(e["proposal_id"] == "p-repair" for e in events if e["stage"].startswith("clarification_"))
        assert any(e["stage"] == "clarification_commit" and e["status"] == "completed" for e in events)
        resumed = client.get("/api/rebuild/runs/" + run["run_id"] + "/events", headers={"Last-Event-ID": "2"})
        assert "id: 2\n" not in resumed.text and "id: 3\n" in resumed.text
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        assert resolve(client, choice).json()["run_id"] == run["run_id"]
        assert client.get(ITEMS).json()["clarifications"] == [resolution]
        assert resolve(client, {"action": "ignore", "reason": "no longer requested"}).status_code == 409
        assert len(SQLiteStore(db).versions(choice["target_memory_id"])) == 2


def test_ignore_validates_and_keeps_only_audited_decision(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        for invalid in ({"action": "ignore"}, {"action": "ignore", "reason": " "},
                        {"action": "confirm"}, {**choice, "action": "ignore", "reason": "x"}):
            assert resolve(client, invalid).status_code == 422
        assert client.post(RESOLVE, json=choice).status_code == 422
        run = resolve(client, {"action": "ignore", "reason": "Duplicate user report"}).json()
        assert run["result"]["status"] == "ignored"
        assert run["result"]["resolution"]["reason"] == "Duplicate user report"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        stored, = client.get(ITEMS).json()["clarifications"]
        assert stored == run["result"] and stored["committed_version_ids"] == []
        assert len(SQLiteStore(db).versions(choice["target_memory_id"])) == 1


def test_status_filters_cache_by_normalized_key_and_track_other_writers(tmp_path):
    db = tmp_path / "memory.sqlite3"
    reader = SQLiteStore(db)
    assert reader.clarifications("one", statuses=()) == ()
    with pytest.raises(ValueError, match="^invalid_clarification_status$"):
        reader.clarifications("one", statuses=("pending", "invalid"))
    assert reader.clarifications("one", statuses=("pending",)) == ()
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        first = reader.clarifications("one", statuses=("ignored", "pending"))
        assert [item.status for item in first] == ["pending"]
        assert reader.clarifications("one", statuses=("pending", "ignored", "ignored")) is first
        assert reader.clarifications("one", statuses=("confirmed",)) == ()
        assert write(client, "later", "correct to C")["status"] == "needs_clarification"
        both = reader.clarifications("one", statuses=("pending", "ignored"))
        assert [item.deferred.proposal.source_id for item in both] == ["repair", "later"]
        assert resolve(client, choice).json()["result"]["status"] == "confirmed"
        confirmed, = reader.clarifications("one", statuses=("confirmed",))
        assert confirmed.deferred.proposal.source_id == "repair"
        remaining, = reader.clarifications("one", statuses=("ignored", "pending"))
        assert remaining.deferred.proposal.source_id == "later"
        assert reader.clarifications("one") == (confirmed, remaining)
        assert reader.clarifications("other", statuses=("pending",)) == ()

    with closing(sqlite3.connect(db)) as conn:
        assert [row[2] for row in conn.execute("PRAGMA index_info(idx_clarifications_session_status)")] == [
            "session_id", "status"]
        assert conn.execute("SELECT proposal_id,status FROM clarifications ORDER BY rowid").fetchall() == [
            ("p-repair", "confirmed"), ("p-later", "pending")]


def test_legacy_four_column_queue_filters_without_migration_and_still_resolves(tmp_path):
    db = tmp_path / "memory.sqlite3"
    reader = SQLiteStore(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""CREATE TABLE clarifications (
            session_id TEXT NOT NULL, proposal_id TEXT NOT NULL,
            source_id TEXT NOT NULL REFERENCES sources(source_id), record_json TEXT NOT NULL,
            PRIMARY KEY(session_id, proposal_id))""")
        schema = conn.execute("SELECT type,name,sql FROM sqlite_master WHERE tbl_name='clarifications'").fetchall()

    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        prepare(client)
        assert write(client, "later", "correct to C")["status"] == "needs_clarification"
        assert resolve(client, {"action": "ignore", "reason": "duplicate"}).json()["result"]["status"] == "ignored"
    digest = sha256(db.read_bytes()).digest()
    pending, = reader.clarifications("one", statuses=("pending",))
    ignored, = reader.clarifications("one", statuses=("ignored",))
    assert (pending.deferred.proposal.source_id, ignored.deferred.proposal.source_id) == ("later", "repair")
    assert reader.clarifications("one") == (ignored, pending)
    assert sha256(db.read_bytes()).digest() == digest
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT type,name,sql FROM sqlite_master WHERE tbl_name='clarifications'").fetchall() == schema


def test_late_finishing_clarification_reader_preserves_newer_cached_status(tmp_path, monkeypatch):
    db = tmp_path / "memory.sqlite3"
    reader = SQLiteStore(db)
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        assert reader.clarifications("one", statuses=("pending",))
        reading_pending, release = Event(), Event()
        decode = Clarification.model_validate_json

        def pause_old_reader(raw):
            if current_thread().name.startswith("old-reader"):
                reading_pending.set()
                assert release.wait(timeout=10)
            return decode(raw)

        monkeypatch.setattr(Clarification, "model_validate_json", staticmethod(pause_old_reader))
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="old-reader") as pool:
            old = pool.submit(reader.clarifications, "one", statuses=("pending", "ignored"))
            try:
                assert reading_pending.wait(timeout=10)
                assert resolve(client, choice).json()["result"]["status"] == "confirmed"
                fresh = reader.clarifications("one", statuses=("confirmed",))
                assert [item.status for item in fresh] == ["confirmed"]
            finally:
                release.set()
            assert [item.status for item in old.result()] == ["pending"]
        assert reader.clarifications("one", statuses=("confirmed",)) is fresh


def test_racing_resolutions_have_one_fact_commit_and_traceable_conflict(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda key: resolve(client, choice, key=key), ("one", "two")))
        assert sorted(r.status_code for r in results) == [200, 409]
        conflict = next(r for r in results if r.status_code == 409)
        failed = client.get(conflict.headers["Location"]).json()
        assert failed["run_state"] == "failed" and failed["error"]["code"] == "clarification_conflict"
        assert len(SQLiteStore(db).versions(choice["target_memory_id"])) == 2


def test_stale_target_and_cross_session_selection_stay_pending(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        client.post("/api/rebuild/sessions", json={"session_id": "two"})
        assert client.get(ITEMS.replace("one", "two")).json()["clarifications"] == []
        assert client.post(RESOLVE.replace("one", "two"), json=choice, headers={"Idempotency-Key": "k"}).status_code == 404
        assert resolve(client, {**choice, "target_memory_id": "foreign-id"}, key="wrong-target").status_code == 409
        assert write(client, "repeat", "live A")["status"] == "completed"
        assert resolve(client, choice, key="stale").status_code == 409
        pending, = client.get(ITEMS).json()["clarifications"]
        assert pending["status"] == "pending"
        refreshed, = pending["candidates"]
        assert refreshed["expected_version_id"] != choice["expected_version_id"]
        reviewed = {**choice, "target_version_id": refreshed["version_id"],
                    "expected_version_id": refreshed["expected_version_id"]}
        response = resolve(client, reviewed, key="reviewed")
        assert response.json()["result"]["status"] == "confirmed", response.text


def test_failed_receipt_transaction_rolls_back_its_fact_and_confirmation_source(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TRIGGER stop_receipt BEFORE UPDATE ON clarifications "
                         "BEGIN SELECT RAISE(ABORT, 'injected receipt failure'); END")
        failed = resolve(client, choice).json()
        assert failed["run_state"] == "failed"
        assert client.get(ITEMS).json()["clarifications"][0]["status"] == "pending"
    snapshot = SQLiteStore(db).read_snapshot("one")
    assert len(snapshot.versions) == 1 and len(snapshot.sources) == 2


def test_interrupted_journal_does_not_repeat_committed_decision(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
        run = resolve(client, choice).json()
        assert run["run_state"] == "completed"
    with closing(sqlite3.connect(db.with_name("memory.runs.sqlite3"))) as conn, conn:
        # Reproduce a crash after the fact transaction, before recording completion.
        conn.execute("DELETE FROM events WHERE run_id=? AND sequence>=?", (run["run_id"], 5))
        conn.execute("UPDATE runs SET state='running', result_json=NULL WHERE run_id=?", (run["run_id"],))
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        recovered = resolve(client, choice).json()
        assert recovered["run_id"] == run["run_id"] and recovered["run_state"] == "interrupted"
        receipt, = client.get(ITEMS).json()["clarifications"]
        assert receipt["resolution_run_id"] == run["run_id"] and receipt["status"] == "confirmed"
        assert len(SQLiteStore(db).versions(choice["target_memory_id"])) == 2


def test_competing_fact_transactions_after_two_successful_domain_reviews(tmp_path):
    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=FixedInputs())) as client:
        choice = prepare(client)
    ready = Barrier(2)

    class ConcurrentStore(SQLiteStore):
        def finish_clarification(self, *args):
            ready.wait(timeout=5)
            return super().finish_clarification(*args)

    def apply(run_id):
        app = ClarificationApplication(ConcurrentStore(db), MemoryService())
        try:
            return app.resolve("one", ResolveCommand("p-repair", Resolution(**choice)), run_id).status
        except StageFailure as exc:
            assert exc.error.stage == "clarification_commit"
            return exc.error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(apply, ("run-1", "run-2"))) == ["clarification_conflict", "confirmed"]
    snapshot = SQLiteStore(db).read_snapshot("one")
    assert len(snapshot.versions) == 2 and len(snapshot.sources) == 3


def test_resolving_a_historical_segment_preserves_the_current_residence(tmp_path):
    class Moves(FixedInputs):
        def extract(self, source):
            proposal, = super().extract(source).proposals
            verb, start, end, _ = source.text.split()
            content = proposal.content.model_copy(update={
                "time": TimeAnnotation(valid_from=date.fromisoformat(start), valid_to=date.fromisoformat(end)),
            })
            return MemoryProposalBatch(proposals=(proposal.model_copy(update={
                "content": content, "explicit_intent": {"move": "change", "correct": "correct"}.get(verb)
            }),))

        def compare(self, proposal, candidates):
            if proposal.explicit_intent == "change":
                return ComparisonResult(relation="contradictory", target_memory_id=candidates[0].memory_id)
            return super().compare(proposal, candidates)

    db = tmp_path / "memory.sqlite3"
    with TestClient(create_app(db, semantic=Moves())) as client:
        first = write(client, "first", "live 2020-01-01 2020-02-29 A")
        first_version, = first["commits"][0]["version_ids"]
        assert write(client, "second", "move 2020-03-01 2020-12-31 B")["status"] == "completed"
        assert write(client, "repair", "correct 2020-01-01 2020-02-29 C")["status"] == "needs_clarification"
        item, = client.get(ITEMS).json()["clarifications"]
        target, = [candidate for candidate in item["candidates"] if candidate["version_id"] == first_version]
        response = resolve(client, {"action": "confirm", "target_memory_id": target["memory_id"],
                                   "target_version_id": first_version, "expected_version_id": target["expected_version_id"]})
        assert response.json()["result"]["status"] == "confirmed", response.text
    with TestClient(create_app(db, semantic=Moves())) as client:
        def historical(params):
            result = client.get(BASE + "/memories", params={"valid_on": "2020-02-15", **params}).json()
            supported = {q["version_id"] for q in result["qualifications"] if q["status"] == "supported"}
            return [v["content"]["object"] for v in result["records"] if v["current_version_id"] in supported]
        assert historical({}) == ["C"]
        assert historical({"known_as_of": BEFORE_CONFIRMATION}) == ["A"]
        current, = client.get(BASE + "/memories").json()["records"]
        assert current["content"]["object"] == "B"
