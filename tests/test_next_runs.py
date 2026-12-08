"""Run lifecycle, request identity and real loopback SSE recovery."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest
import uvicorn

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.adapters.runs import SQLiteRunStore
from temporal_memory_next.api import create_app
from temporal_memory_next.bootstrap import build_runtime
from temporal_memory_next.semantic.mock import MockSemanticAdapter


class CountingSemantic(MockSemanticAdapter):
    def __init__(self, *, block=False, fail=False):
        self.extract_calls, self.answer_calls = 0, 0
        self.entered, self.release = threading.Event(), threading.Event()
        self.fail = fail
        if not block:
            self.release.set()

    def extract(self, source):
        self.extract_calls += 1
        self.entered.set()
        if not self.release.wait(8):
            raise TimeoutError("test_block_timeout")
        if self.fail:
            raise ValueError("injected_extraction_failure")
        return super().extract(source)

    def answer(self, *args, **kwargs):
        self.answer_calls += 1
        return super().answer(*args, **kwargs)


def wait_done(client, run_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(f"/api/rebuild/runs/{run_id}")
        assert response.status_code == 200
        if response.json()["run_state"] in ("completed", "failed", "interrupted"):
            return response.json()
        time.sleep(0.02)
    pytest.fail("run did not terminate")


def message(client, *, key=None, source_id=None, text="我喜欢 Python", wait=True):
    body = {"text": text}
    if source_id is not None:
        body["source_id"] = source_id
    return client.post("/api/rebuild/sessions/s/messages", params={"wait": str(wait).lower()},
                       headers={"Idempotency-Key": key} if key else {}, json=body)


@pytest.mark.parametrize("identity", ["header", "source"])
def test_same_request_keeps_defaults_and_calls_model_once(tmp_path, identity):
    path, model = tmp_path / "memory.sqlite3", CountingSemantic()
    args = {"key": "same"} if identity == "header" else {"source_id": "same-source"}
    with TestClient(create_app(path, semantic=model)) as client:
        first, second = message(client, **args), message(client, **args)
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert model.extract_calls == 1
        record = SQLiteStore(path).snapshot("s")[0]
        assert len(SQLiteStore(path).versions(record.memory_id)) == 1


def test_changed_payload_with_same_key_is_conflict_before_model(tmp_path):
    model = CountingSemantic()
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        assert message(client, key="same").status_code == 200
        conflict = message(client, key="same", text="我喜欢 Go")
        assert conflict.status_code == 409
        assert model.extract_calls == 1


def test_requests_without_identity_remain_independent(tmp_path):
    model = CountingSemantic()
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        first, second = message(client), message(client)
        assert first.json()["run_id"] != second.json()["run_id"]
        assert model.extract_calls == 2


def test_keys_are_scoped_by_session_and_operation(tmp_path):
    model = CountingSemantic()
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        first = message(client, key="shared").json()
        other = client.post("/api/rebuild/sessions/other/messages", headers={"Idempotency-Key": "shared"},
                            json={"text": "我喜欢 Go"}).json()
        query = client.post("/api/rebuild/sessions/s/queries", headers={"Idempotency-Key": "shared"},
                            json={"question": "我喜欢什么"}).json()
        assert len({first["run_id"], other["run_id"], query["run_id"]}) == 3
        assert model.extract_calls == 2 and model.answer_calls == 1
        assert query["result"]["answer_mode"] == "model"


def test_timestamp_offsets_do_not_create_false_request_conflicts(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        original = client.post("/api/rebuild/sessions/s/messages", headers={"Idempotency-Key": "time"}, json={
            "text": "我喜欢 Python", "message_at": "2026-11-01T12:00:00Z", "known_at": "2026-11-01T12:00:00Z",
        })
        equivalent = client.post("/api/rebuild/sessions/s/messages", headers={"Idempotency-Key": "time"}, json={
            "text": "我喜欢 Python", "message_at": "2026-11-01T20:00:00+08:00", "known_at": "2026-11-01T20:00:00+08:00",
        })
        assert equivalent.status_code == 200 and original.json() == equivalent.json()


def test_concurrent_duplicate_submissions_share_running_operation(tmp_path):
    model = CountingSemantic(block=True)
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        try:
            with ThreadPoolExecutor(max_workers=6) as pool:
                responses = list(pool.map(lambda _: message(client, key="one", wait=False), range(6)))
            assert model.entered.wait(2)
            assert {r.status_code for r in responses} == {202}
            ids = {r.json()["run_id"] for r in responses}
            assert len(ids) == 1 and model.extract_calls == 1
        finally:
            model.release.set()
        result = wait_done(client, ids.pop())
        assert result["run_state"] == "completed"


def test_restart_recovers_result_and_idempotent_query(tmp_path):
    path, first_model = tmp_path / "memory.sqlite3", CountingSemantic()
    with TestClient(create_app(path, semantic=first_model)) as client:
        saved = message(client, key="write").json()
        query = client.post("/api/rebuild/sessions/s/queries", headers={"Idempotency-Key": "query"},
                            json={"question": "我喜欢什么"}).json()
    second_model = CountingSemantic()
    with TestClient(create_app(path, semantic=second_model)) as client:
        assert client.get(f"/api/rebuild/runs/{saved['run_id']}").json() == saved
        assert message(client, key="write").json() == saved
        replay = client.post("/api/rebuild/sessions/s/queries", headers={"Idempotency-Key": "query"},
                             json={"question": "我喜欢什么"}).json()
        assert replay == query
        assert second_model.extract_calls == second_model.answer_calls == 0


def test_failed_run_preserves_source_and_is_not_retried(tmp_path):
    path, model = tmp_path / "memory.sqlite3", CountingSemantic(fail=True)
    with TestClient(create_app(path, semantic=model)) as client:
        failed = message(client, key="bad", source_id="original")
        assert failed.status_code == 200
        run_id = failed.json()["run_id"]
        result = client.get(f"/api/rebuild/runs/{run_id}").json()
        assert result["run_state"] == "failed"
        assert "injected_extraction_failure" in result["error"]["message"]
        assert result["error"]["stage"] == "semantic"
        assert result["result"]["status"] == "incomplete"
        assert result["result"]["source_saved"] is True
        assert message(client, key="bad", source_id="original").status_code == 200
        assert model.extract_calls == 1
        assert SQLiteStore(path).source("original").text == "我喜欢 Python"
        assert SQLiteStore(path).snapshot("s") == ()


def test_graph_refresh_is_independent_of_committed_write(tmp_path, monkeypatch):
    from temporal_memory_next.application.browse import BrowseApplication

    def broken(self, request):
        raise RuntimeError("projection_failed")

    monkeypatch.setattr(BrowseApplication, "graph", broken)
    path = tmp_path / "memory.sqlite3"
    with TestClient(create_app(path), raise_server_exceptions=False) as client:
        success = message(client, key="success").json()
        assert success["run_state"] == "completed"
        assert not any(e["stage"] == "graph_projection" for e in success["events"])
        failure = client.get("/api/rebuild/sessions/s/graph")
        assert failure.status_code == 500
        assert failure.json()["error"]["code"] == "request_execution_failed"
        assert len(SQLiteStore(path).snapshot("s")) == 1
        assert client.get(f"/api/rebuild/runs/{success['run_id']}").json() == success


def test_partial_message_failure_reports_committed_artifacts(tmp_path):
    class FailSecond(CountingSemantic):
        comparisons = 0

        def compare(self, proposal, candidates):
            self.comparisons += 1
            if self.comparisons == 1:  # first proposal has no candidates
                raise ValueError("second_proposal_failed")
            return super().compare(proposal, candidates)

    path, model = tmp_path / "memory.sqlite3", FailSecond()
    with TestClient(create_app(path, semantic=model)) as client:
        failed = message(client, key="partial", text="我喜欢 Python、Go").json()
        assert failed["run_state"] == "failed"
        assert failed["result"]["status"] == "partial"
        assert len(failed["result"]["commits"]) == 1
        assert len(failed["result"]["pending_proposal_ids"]) == 1
        assert failed["error"]["stage"] == "comparison"
        assert failed["error"]["proposal_id"] == failed["result"]["pending_proposal_ids"][0]
        commits = [e for e in failed["events"] if e["stage"] == "commit" and e["status"] == "completed"]
        assert len(commits) == 1
        assert [r.memory_id for r in SQLiteStore(path).snapshot("s")] == commits[0]["artifact_ids"]
        message(client, key="partial", text="我喜欢 Python、Go")
        assert model.extract_calls == 1


@pytest.mark.parametrize("cursor", [0, 1, 3, 999])
def test_sse_replays_only_events_after_cursor(tmp_path, cursor):
    model = CountingSemantic()
    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=model)) as client:
        result = message(client).json()
        events = result["events"]
        assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
        response = client.get(f"/api/rebuild/runs/{result['run_id']}/events", headers={"Last-Event-ID": str(cursor)})
        ids = [int(line[4:]) for line in response.text.splitlines() if line.startswith("id: ")]
        assert ids == [e["sequence"] for e in events if e["sequence"] > cursor]
        assert model.extract_calls == 1


def test_sse_unknown_run_and_invalid_cursor_are_http_errors(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        assert client.get("/api/rebuild/runs/missing/events").status_code == 404
        result = message(client).json()
        url = f"/api/rebuild/runs/{result['run_id']}/events"
        assert client.get(url, headers={"Last-Event-ID": "bad"}).status_code == 422
        assert client.get(url, params={"after": -1}).status_code == 422


def test_sse_query_cursor_and_header_precedence(tmp_path):
    with TestClient(create_app(tmp_path / "memory.sqlite3")) as client:
        result = message(client).json()
        url = f"/api/rebuild/runs/{result['run_id']}/events"
        response = client.get(url, params={"after": 2})
        assert response.text.startswith("id: 3\n")
        response = client.get(url, params={"after": 2}, headers={"Last-Event-ID": "3"})
        assert response.text.startswith("id: 4\n")


def test_answer_fallback_is_completed_run_with_separate_model_error(tmp_path):
    class BrokenAnswer(CountingSemantic):
        def answer(self, *args, **kwargs):
            raise TimeoutError("injected_answer_timeout")

    with TestClient(create_app(tmp_path / "memory.sqlite3", semantic=BrokenAnswer())) as client:
        message(client)
        result = client.post("/api/rebuild/sessions/s/queries", json={"question": "我喜欢什么"}).json()
        assert result["run_state"] == "completed"
        assert result["result"]["answer_mode"] == "fallback"
        assert result["result"]["answer_error"] == "answer_timeout"
        assert any(e["stage"] == "answer" and e["status"] == "failed" for e in result["events"])


def test_only_one_runtime_can_recover_and_execute_a_journal(tmp_path):
    path = tmp_path / "memory.sqlite3"
    runtime = build_runtime(path)
    try:
        with pytest.raises(RuntimeError, match="run_journal_already_owned"):
            build_runtime(path)
    finally:
        runtime["runs"].close()
    reopened = build_runtime(path)
    reopened["runs"].close()


@pytest.mark.parametrize("started", [False, True])
def test_abrupt_process_exit_is_marked_interrupted_without_reexecution(tmp_path, started):
    path = tmp_path / "memory.sqlite3"
    code = """
import json, os, sys
from pathlib import Path
from temporal_memory_next.bootstrap import build_runtime
runtime=build_runtime(Path(sys.argv[1]))
payload=json.dumps({'run_protocol':'next-runs-v2','command':{'text':'abandoned'}})
run,_=runtime['journal'].claim('s','write',payload,'abandoned')
if sys.argv[2]=='yes': runtime['journal'].start(run.run_id)
Path(sys.argv[3]).write_text(run.run_id,encoding='utf-8')
os._exit(0)
"""
    marker = tmp_path / "run.txt"
    subprocess.run([sys.executable, "-c", code, str(path), "yes" if started else "no", str(marker)],
                   check=True, timeout=10, capture_output=True)
    run_id, model = marker.read_text(encoding="utf-8"), CountingSemantic()
    with TestClient(create_app(path, semantic=model)) as client:
        result = client.get(f"/api/rebuild/runs/{run_id}").json()
        assert result["run_state"] == "interrupted"
        assert result["run_protocol"] == "next-runs-v2"
        assert result["error"]["code"] == "execution_interrupted"
        assert result["events"][-1]["error"]["code"] == "execution_interrupted"
        assert model.extract_calls == 0
    with TestClient(create_app(path)) as client:
        assert client.get(f"/api/rebuild/runs/{run_id}").json() == result


def test_live_tcp_sse_arrives_before_model_finishes_and_resumes(tmp_path):
    model = CountingSemantic(block=True)
    app = create_app(tmp_path / "memory.sqlite3", semantic=model)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    address = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        with httpx.Client(base_url=address, timeout=5, trust_env=False) as client:
            pending = message(client, key="live", wait=False)
            assert pending.status_code == 202 and model.entered.wait(2)
            run_id = pending.json()["run_id"]
            with client.stream("GET", f"/api/rebuild/runs/{run_id}/events") as response:
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        if event["stage"] == "source":
                            last = event["sequence"]
                            break
            assert not model.release.is_set()
            assert client.get(f"/api/rebuild/runs/{run_id}").json()["run_state"] == "running"
            model.release.set()
            result = wait_done(client, run_id)
            resumed = client.get(f"/api/rebuild/runs/{run_id}/events", headers={"Last-Event-ID": str(last)})
            ids = [int(line[4:]) for line in resumed.text.splitlines() if line.startswith("id: ")]
            assert ids == [e["sequence"] for e in result["events"] if e["sequence"] > last]
            assert model.extract_calls == 1
    finally:
        model.release.set()
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert not thread.is_alive()
