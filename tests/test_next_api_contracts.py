"""Public next API contract: typed outcomes, traceable failures and archives."""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading
import time

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.adapters.runs import SQLiteRunStore
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.api import create_app
from temporal_memory_next.semantic.mock import MockSemanticAdapter


def test_openapi_declares_real_responses_and_discriminated_results(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        schema = client.get("/openapi.json").json()
        for action in ("messages", "queries"):
            responses = schema["paths"][f"/api/rebuild/sessions/{{session_id}}/{action}"]["post"]["responses"]
            assert {"200", "202", "409", "422"} <= responses.keys()
            assert responses["200"]["content"]["application/json"]["schema"]
            assert responses["422"]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
        models = schema["components"]["schemas"]
        for name in ("WriteRunResponse", "QueryRunResponse", "LegacyRunResponse", "RunEvent",
                     "SessionResponse", "HealthResponse", "BrowseResponse", "GraphResponse"):
            assert name in models
        assert models["WriteRunResponse"]["properties"]["kind"]["const"] == "write"
        assert models["QueryRunResponse"]["properties"]["kind"]["const"] == "query"
        assert "status" not in models["WriteRunResponse"]["properties"]
        assert schema["info"]["version"] == "0.2.0a1"

        def check_discriminators(value):
            if isinstance(value, dict):
                mapping = value.get("discriminator", {}).get("mapping", {})
                assert all(isinstance(target, str) for target in mapping.values())
                for child in value.values():
                    check_discriminators(child)
            elif isinstance(value, list):
                for child in value:
                    check_discriminators(child)

        check_discriminators(schema)


def test_request_errors_are_distinct_from_failed_execution(tmp_path):
    class Timeout(MockSemanticAdapter):
        def extract(self, source):
            raise TimeoutError("service_unavailable")

    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=Timeout())) as client:
        invalid = client.post("/api/rebuild/sessions/s/messages", json={"text": "hello", "message_at": "yesterday"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "request_invalid"
        assert invalid.json()["error"]["stage"] == "request"
        assert invalid.json()["issues"][0]["location"][-1] == "message_at"
        failed = client.post("/api/rebuild/sessions/s/messages", json={"text": "hello"})
        assert failed.status_code == 200
        body = failed.json()
        assert "detail" not in body and "status" not in body
        assert body["api_protocol"] == "next-api-v1" and body["run_protocol"] == "next-runs-v2"
        assert body["error"]["code"] == "semantic_timeout"
        assert body["result"]["source_saved"] is True
        assert body["result"]["status"] == "incomplete"
        assert client.get(f"/api/rebuild/runs/{body['run_id']}").json() == body
        failed_step = [e for e in body["events"] if e["stage"] == "semantic"]
        assert [e["status"] for e in failed_step] == ["started", "failed"]
        assert len({e["step_id"] for e in failed_step}) == 1
        assert failed_step[-1]["error"] == body["error"]
        assert all(e["event_protocol"] == "next-events-v2" for e in body["events"])


def test_source_failure_does_not_claim_evidence_was_saved(tmp_path, monkeypatch):
    def fail(self, source):
        raise OSError("storage_unavailable")

    monkeypatch.setattr(SQLiteStore, "save_source", fail)
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        body = client.post("/api/rebuild/sessions/s/messages", json={"text": "hello"}).json()
        assert body["run_state"] == "failed"
        assert body["result"]["source_saved"] is False
        assert body["result"]["commits"] == []
        assert body["error"]["stage"] == "source"
        assert not any(e["stage"] == "source" and e["status"] == "completed" for e in body["events"])


def test_repeated_steps_have_distinct_ids_and_proposal_links(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        result = client.post("/api/rebuild/sessions/s/messages", json={"text": "我喜欢 Python、Go"}).json()
        events = result["events"]
        commits = [e for e in events if e["stage"] == "commit"]
        assert len(commits) == 4
        assert len({e["step_id"] for e in commits}) == 2
        assert len({e["proposal_id"] for e in commits}) == 2
        for pid in {e["proposal_id"] for e in commits}:
            assert [e["status"] for e in commits if e["proposal_id"] == pid] == ["started", "completed"]
        assert events[-1]["stage"] == "run" and events[-1]["status"] == "completed"
        cursor = commits[0]["sequence"]
        resumed = client.get(f"/api/rebuild/runs/{result['run_id']}/events", headers={"Last-Event-ID": str(cursor)})
        assert "event:" not in resumed.text
        payloads = [json.loads(line[6:]) for line in resumed.text.splitlines() if line.startswith("data: ")]
        assert payloads == [e for e in events if e["sequence"] > cursor]


def test_wait_true_also_waits_for_an_existing_idempotent_run(tmp_path):
    class Blocking(MockSemanticAdapter):
        calls = 0

        def __init__(self):
            self.entered, self.release = threading.Event(), threading.Event()

        def extract(self, source):
            self.calls += 1
            self.entered.set()
            assert self.release.wait(5)
            return super().extract(source)

    model = Blocking()
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        url = "/api/rebuild/sessions/s/messages"
        body, headers = {"text": "我喜欢 Python"}, {"Idempotency-Key": "operation-1"}
        first = client.post(url, json=body, headers=headers, params={"wait": "false"})
        assert first.status_code == 202 and model.entered.wait(2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(client.post, url, json=body, headers=headers, params={"wait": "true"})
            try:
                time.sleep(0.05)
                assert not waiting.done()
            finally:
                model.release.set()
            completed = waiting.result(timeout=5)
        assert completed.status_code == 200
        assert completed.json()["run_id"] == first.json()["run_id"]
        assert completed.json()["run_state"] == "completed" and model.calls == 1
        conflict = client.post(url, json={"text": "我喜欢 Go"}, headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "request_key_payload_mismatch"


def test_session_and_source_version_read_contracts(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        assert client.post("/api/rebuild/sessions", json={"session_id": "a/b"}).status_code == 422
        assert client.get("/api/rebuild/sessions/missing").status_code == 404
        assert client.get("/api/rebuild/sessions/missing/memories").status_code == 404
        client.post("/api/rebuild/sessions", json={"session_id": "other"})
        result = client.post("/api/rebuild/sessions/s/messages", json={"text": "我喜欢 Python", "source_id": "e1"}).json()
        sessions = client.get("/api/rebuild/sessions").json()["sessions"]
        assert {s["session_id"] for s in sessions} == {"s", "other"}
        assert client.get("/api/rebuild/sessions/s").json()["session_id"] == "s"
        source = client.get("/api/rebuild/sessions/s/sources/e1").json()["source"]
        assert source["text"] == "我喜欢 Python"
        mid = result["result"]["commits"][0]["memory_ids"][0]
        versions = client.get(f"/api/rebuild/sessions/s/memories/{mid}/versions").json()["versions"]
        assert versions[0]["version_id"] == result["result"]["commits"][0]["version_ids"][0]
        assert client.get("/api/rebuild/sessions/other/sources/e1").status_code == 404
        assert client.get(f"/api/rebuild/sessions/other/memories/{mid}/versions").status_code == 404
        cutoff = {"known_as_of": "2000-01-01T00:00:00Z"}
        assert client.get("/api/rebuild/sessions/s/sources/e1", params=cutoff).status_code == 404
        assert client.get(f"/api/rebuild/sessions/s/memories/{mid}/versions", params=cutoff).status_code == 404
        graph = client.get("/api/rebuild/sessions/s/graph").json()
        assert graph["api_protocol"] == "next-api-v1"
        assert graph["graph"]["edges"]


def test_archived_run_and_events_are_not_upgraded_or_rewritten(tmp_path):
    path = tmp_path / "memory.sqlite3"
    journal = SQLiteRunStore(path.with_name("memory.runs.sqlite3"))
    journal.create_session("s")
    old_result = json.dumps({"write_protocol": "next-write-v2", "status": "partial", "archived": True})
    old_event = json.dumps({"run_id": "old", "sequence": 1, "stage": "write", "status": "failed",
                            "occurred_at": "2026-01-01T00:00:00Z", "error": "old_error", "artifact_ids": []})
    with sqlite3.connect(journal.path) as db:
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("old", "s", "write", "old-key", '{}', "failed", "2026-01-01T00:00:00Z",
                    "2026-01-01T00:00:00Z", old_result, "old_error"))
        db.execute("INSERT INTO events VALUES(?,?,?)", ("old", 1, old_event))
    with TestClient(create_app(path)) as client:
        result = client.get("/api/rebuild/runs/old").json()
        assert result["run_protocol"] == "next-runs-v1"
        assert result["result"] == json.loads(old_result)
        assert result["error"] == "old_error"
        assert result["events"][0]["event_protocol"] == "next-events-v1"
        assert result["events"][0]["step_id"] is None
        assert client.post("/api/rebuild/sessions/s/messages", json={"text": "hello"},
                           headers={"Idempotency-Key": "old-key"}).status_code == 409
    with sqlite3.connect(journal.path) as db:
        assert db.execute("SELECT result_json FROM runs WHERE run_id='old'").fetchone()[0] == old_result
        assert db.execute("SELECT event_json FROM events WHERE run_id='old'").fetchone()[0] == old_event


def test_read_routes_use_the_same_explicit_http_time_contract(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        written = client.post("/api/rebuild/sessions/s/messages", json={
            "text": "我喜欢 Python", "source_id": "e1",
            "message_at": "2026-11-01T12:00:00Z", "known_at": "2026-11-01T12:00:00Z",
        }).json()
        mid = written["result"]["commits"][0]["memory_ids"][0]
        routes = ["/api/rebuild/sessions/s/memories", "/api/rebuild/sessions/s/graph",
                  "/api/rebuild/sessions/s/sources/e1", f"/api/rebuild/sessions/s/memories/{mid}/versions"]
        for route in routes:
            for stamp in ("2026-11-02T00:00:00Z", "2026-11-02T08:00:00+08:00"):
                assert client.get(route, params={"known_as_of": stamp}).status_code == 200
            for invalid in ("1793534400", "2026-11-02T00:00:00", "not-a-date"):
                response = client.get(route, params={"known_as_of": invalid})
                assert response.status_code == 422
                assert response.json()["error"]["code"] == "request_invalid"
                assert response.json()["issues"][0]["location"][-1] == "known_as_of"
        for route in routes[:2]:
            assert client.get(route, params={"valid_on": "2026-11-01"}).status_code == 200
            for invalid in ("1793534400", "20261101", "2026-02-30", "2026-11-01T00:00:00",
                            "2026-11-01T00:00:00Z"):
                response = client.get(route, params={"valid_on": invalid})
                assert response.status_code == 422
                assert response.json()["issues"][0]["location"][-1] == "valid_on"


@pytest.mark.parametrize("state", ["queued", "running"])
def test_unfinished_legacy_run_stays_frozen_and_sse_closes(tmp_path, state):
    path = tmp_path / "memory.sqlite3"
    journal = SQLiteRunStore(path.with_name("memory.runs.sqlite3"))
    journal.create_session("s")
    stamp = "2026-01-01T08:00:00+08:00"
    request_json = '{ "text": "归档输入", "source_id": "original" }'
    old_event = json.dumps({"run_id": "old", "sequence": 1, "stage": "run", "status": "started",
                            "occurred_at": stamp, "error": None, "artifact_ids": []}, ensure_ascii=False)
    with sqlite3.connect(journal.path) as db:
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("old", "s", "write", "old-key", request_json, state, stamp, stamp, None, None))
        if state == "running":
            db.execute("INSERT INTO events VALUES(?,?,?)", ("old", 1, old_event))
        before_row = db.execute("SELECT * FROM runs WHERE run_id='old'").fetchone()
        before_events = db.execute("SELECT sequence,CAST(event_json AS BLOB) FROM events WHERE run_id='old'").fetchall()
    for _ in range(2):
        with TestClient(create_app(path)) as client:
            result = client.get("/api/rebuild/runs/old").json()
            assert result["run_protocol"] == "next-runs-v1" and result["run_state"] == state
            assert result["error"] is None
            stream = client.get("/api/rebuild/runs/old/events")
            assert stream.status_code == 200
            received = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
            assert received == result["events"]
            assert ": waiting" not in stream.text
            assert client.get("/api/rebuild/runs/old/events", headers={"Last-Event-ID": "1"}).text == ""
    with sqlite3.connect(journal.path) as db:
        assert db.execute("SELECT * FROM runs WHERE run_id='old'").fetchone() == before_row
        assert db.execute("SELECT sequence,CAST(event_json AS BLOB) FROM events WHERE run_id='old'").fetchall() == before_events
