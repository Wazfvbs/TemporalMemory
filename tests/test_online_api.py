"""API integration tests use only explicit fixtures and local injected backends."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from temporal_memory.api.app import create_app
from temporal_memory.api.contracts import now
from temporal_memory.api.ledger import Ledger
from temporal_memory.api.mock import FIXTURES
from temporal_memory.api.mock import FixtureChat
from temporal_memory.providers.base import ModelCallError


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        yield client


def session(client, mode="mock"):
    response = client.post("/api/sessions", json={"title": "在线验收", "mode": mode})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def complete(client, rid):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        response = client.get(f"/api/runs/{rid}")
        assert response.status_code == 200, response.text
        run = response.json()
        if run["status"] in {"succeeded", "failed", "interrupted"}:
            return run
        sleep(0.02)
    pytest.fail("local mock job did not finish")


def message(client, sid, fixture, key=None, **kwargs):
    body = {"text": FIXTURES[fixture][0], "fixture_id": fixture, "idempotency_key": key or fixture, **kwargs}
    response = client.post(f"/api/sessions/{sid}/messages", json=body)
    assert response.status_code == 202, response.text
    run = complete(client, response.json()["run_id"])
    assert run["status"] == "succeeded", json.dumps(run, ensure_ascii=False)
    return run, body


def query(client, sid, spec, key="query"):
    response = client.post(f"/api/sessions/{sid}/queries", json={"idempotency_key": key,
        "confirmed": True, "query": {"known_as_of": now().isoformat(), **spec}})
    assert response.status_code == 202, response.text
    run = complete(client, response.json()["run_id"])
    assert run["status"] == "succeeded", json.dumps(run, ensure_ascii=False)
    return run


def test_online_write_state_history_graph_and_trace(client):
    sid = session(client)
    before = now().isoformat()
    first, _ = message(client, sid, "residence-beijing", recorded_at=(now() - timedelta(days=2)).isoformat())
    cutoff = now().isoformat()
    second, _ = message(client, sid, "residence-shanghai", recorded_at=(now() - timedelta(days=1)).isoformat())
    current = query(client, sid, {"predicate": "primary_residence"})
    assert current["result"]["answer"] == "上海"
    past = query(client, sid, {"predicate": "primary_residence", "known_as_of": cutoff}, key="past")
    assert past["result"]["answer"] == "北京"
    unknown = query(client, sid, {"predicate": "primary_residence", "known_as_of": before}, key="empty")
    assert unknown["result"]["status"] == "unknown"
    assert not unknown["result"]["evidence"]
    historical = query(client, sid, {"predicate": "primary_residence", "mode": "strict_history",
                                   "valid_on": "2026-01-01"}, key="history")
    assert historical["result"]["status"] == "unknown"
    graph = client.get(f"/api/sessions/{sid}/graph").json()
    assert {e["object"] for e in graph["edges"]} == {"上海"}
    assert graph["edges"][0]["state_status"] == "supported"
    assert graph["edges"][0]["temporal_status"] == "unknown"
    memories = client.get(f"/api/sessions/{sid}/memories").json()["items"]
    assert len(memories) == 2
    assert all(item["assertion"]["memory"]["valid_to"] is None for item in memories)
    assert len(client.get(f"/api/sessions/{sid}/memories", params={"known_as_of": cutoff}).json()["items"]) == 1
    assert client.get(f"/api/sessions/{sid}/memories/{memories[1]['id']}",
                      params={"known_as_of": before}).status_code == 404
    events = second["events"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert len({e["occurred_at"] for e in events}) > 3
    policy = next(e for e in events if e["stage"] == "policy" and e["status"] == "completed")
    assert policy["artifact"]["database_committed"] is True
    retrieval = next(e for e in events if e["stage"] == "retrieval")
    assert retrieval["artifact"]["prior_shared_state"]["value"] == "北京"
    assert second["result"]["usage"]["chat_calls"] == 2
    assert second["result"]["usage"]["embedding_calls"] == 0


def test_two_hops_and_draft_confirmation(client):
    sid = session(client)
    before = now().isoformat()
    message(client, sid, "project-member")
    message(client, sid, "project-language")
    result = query(client, sid, {"kind": "graph", "target": "Python", "mode": "strict_history",
                               "valid_on": "2026-05-13"})["result"]
    assert result["status"] == "evidence_found", result
    assert any(len(p["steps"]) == 2 for p in result["result"]["paths"])
    assert result["result"]["budget"]["fact_count"] == 2
    draft = client.post(f"/api/sessions/{sid}/query-drafts", json={"question": "我与 Python 有什么关联"}).json()
    assert draft["status"] == "needs_confirmation", draft
    assert draft["query"]["target"] == "Python"
    assert draft["model_calls"] == 0
    hidden = client.post(f"/api/sessions/{sid}/query-drafts",
                         json={"question": "我与 Python 有什么关联", "known_as_of": before}).json()
    assert hidden["status"] == "needs_input"
    assert "Python" not in hidden["visible_entities"]
    response = client.post(f"/api/sessions/{sid}/queries", json={"idempotency_key": "no",
                           "confirmed": False, "query": draft["query"]})
    assert response.status_code == 422
    incomplete = query(client, sid, {"kind": "graph", "target": "Python", "mode": "strict_history",
        "valid_on": "2026-05-13", "assertion_budget": 1}, key="limited")["result"]
    assert incomplete["status"] != "evidence_found"


def test_memory_browse_merges_sources_without_spending_answer_budget(client):
    sid = session(client)
    first, _ = message(client, sid, "likes-python", key="first")
    cutoff = now().isoformat()
    message(client, sid, "likes-go")
    message(client, sid, "likes-python", key="repeat-1")
    message(client, sid, "likes-python", key="repeat-2")
    view = client.get(f"/api/sessions/{sid}/memories").json()
    assert len(view["items"]) == 4  # Original evidence remains individually accessible.
    assert len(view["memories"]) == 2
    python = next(m for m in view["memories"] if m["assertion"]["memory"]["object"] == "Python")
    assert python["source_count"] == 3
    assert {a["event"]["action"] for a in python["storage_actions"]} == {"ADD", "MERGE"}
    assert python["memory_status"] == "recorded" and python["temporal_status"] == "not_requested"
    graph = client.get(f"/api/sessions/{sid}/graph", params={"view": "browse"}).json()
    assert not graph["answer_budget_applied"] and not graph["incomplete"]
    assert {n["label"] for n in graph["nodes"] if n["kind"] == "memory"} == {"Python", "Go"}
    assert len({aid for e in graph["edges"] for aid in e["assertion_ids"]}) == 4
    past = client.get(f"/api/sessions/{sid}/memories", params={"known_as_of": cutoff}).json()
    assert len(past["memories"]) == 1 and past["memories"][0]["source_count"] == 1
    hidden = client.get(f"/api/sessions/{sid}/graph", params={"view": "browse", "known_as_of": cutoff}).json()
    assert {n["label"] for n in hidden["nodes"]} == {"user", "Python"}
    strict = client.get(f"/api/sessions/{sid}/memories", params={"mode": "strict_history", "valid_on": "2026-05-13"}).json()
    assert all(m["temporal_status"] == "unknown" for m in strict["memories"])
    # This fixture's Go relation remains CONFIRM; time selection must not
    # change that policy decision or downgrade the accepted Python statement.
    assert {m["id"]: m["memory_status"] for m in strict["memories"]} == {
        m["id"]: m["memory_status"] for m in view["memories"]}
    assert first["result"]["usage"]["real_api_calls"] == 0


def test_memory_browse_retains_observation_history_and_confirms(client):
    sid = session(client)
    message(client, sid, "residence-beijing", recorded_at=(now() - timedelta(days=2)).isoformat())
    cutoff = now().isoformat()
    message(client, sid, "residence-shanghai", recorded_at=(now() - timedelta(days=1)).isoformat())
    memories = client.get(f"/api/sessions/{sid}/memories").json()["memories"]
    by_value = {m["assertion"]["memory"]["object"]: m for m in memories}
    assert by_value["北京"]["memory_status"] == "superseded"
    assert by_value["上海"]["memory_status"] == "recorded"
    assert by_value["上海"]["storage_actions"][0]["event"]["action"] == "CONFIRM"
    assert all(m["assertion"]["memory"]["valid_to"] is None for m in memories)
    past = client.get(f"/api/sessions/{sid}/memories", params={"known_as_of": cutoff}).json()["memories"]
    assert len(past) == 1 and past[0]["memory_status"] == "recorded"


def test_memory_browse_strict_dated_relation_keeps_v3_payload(client):
    sid = session(client)
    message(client, sid, "project-language")
    for day, expected in [("2026-05-13", "supported"), ("2026-05-14", "unknown")]:
        graph = client.get(f"/api/sessions/{sid}/graph", params={"view": "browse", "mode": "strict_history", "valid_on": day})
        assert graph.status_code == 200, graph.text
        assert all(e["temporal_status"] == expected for e in graph.json()["edges"])


@pytest.mark.parametrize("fixture", ["empty", "residence-beijing"])
def test_idempotency_and_sse_resume(client, fixture):
    sid = session(client)
    original, body = message(client, sid, fixture)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.post(f"/api/sessions/{sid}/messages", json=body), range(8)))
    assert all(r.status_code == 202 and r.json()["run_id"] == original["id"] for r in responses)
    conflict = client.post(f"/api/sessions/{sid}/messages", json={**body, "text": "更改了原文"})
    assert conflict.status_code == 409
    cutoff = 3
    with client.stream("GET", f"/api/runs/{original['id']}/events", headers={"Last-Event-ID": str(cutoff)}) as response:
        lines = list(response.iter_lines())
    ids = [int(line[4:]) for line in lines if line.startswith("id: ")]
    assert ids == list(range(cutoff + 1, len(original["events"]) + 1))
    assert "event: end" in lines
    assert len(client.get(f"/api/sessions/{sid}/messages").json()["items"]) == 1


def test_unsupported_mock_is_failure_not_confirm_or_fake_fact(client):
    sid = session(client)
    response = client.post(f"/api/sessions/{sid}/messages", json={"idempotency_key": "unsupported", "text": "任意新文本"})
    failed = complete(client, response.json()["run_id"])
    assert failed["status"] == "failed"
    assert failed["result"]["error"]["attempts"][0]["status"] == "mock_requires_exact_fixture"
    assert len(client.get(f"/api/sessions/{sid}/messages").json()["items"]) == 1
    assert client.get(f"/api/sessions/{sid}/memories").json()["items"] == []
    assert not any(e["stage"] == "storage" and e["status"] == "completed" for e in failed["events"])


def test_restart_marks_unfinished_without_resubmitting(tmp_path):
    ledger = Ledger(tmp_path)
    sid = ledger.create_session("断流", "mock")["id"]
    rid, _ = ledger.reserve(sid, "message", "key", {"text": "hello"})
    ledger.start(rid)
    recovered = Ledger(tmp_path)
    assert recovered.run(rid)["status"] == "interrupted"
    assert recovered.run(rid)["result"]["error"]["code"] == "server_restarted"
    assert recovered.events(rid)[-1]["status"] == "interrupted"


def test_local_boundaries_and_no_live_default(client):
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/sessions", json={"mode": "live"}).status_code == 403
    assert client.post("/api/sessions", json={}, headers={"Origin": "https://example.org"}).status_code == 403
    assert client.get("/api/sessions/missing/memories").status_code == 404
    sid = session(client)
    assert client.post(f"/api/sessions/{sid}/messages", json={"text": "x", "idempotency_key": "x",
        "recorded_at": (now() + timedelta(days=1)).isoformat()}).status_code == 422
    bad = client.post(f"/api/sessions/{sid}/queries", json={"confirmed": True, "idempotency_key": "bad",
        "query": {"predicate": "invented"}})
    assert bad.status_code == 422
    multi = client.post(f"/api/sessions/{sid}/queries", json={"confirmed": True, "idempotency_key": "multi",
        "query": {"predicate": "likes_language", "known_as_of": now().isoformat()}})
    assert multi.status_code == 422
    assert "state_requires_single" in multi.text
    assert client.get("/openapi.json").status_code == 200


def test_same_day_conflict_and_multivalue_are_not_rewritten(client):
    sid = session(client)
    message(client, sid, "residence-beijing")
    message(client, sid, "residence-shanghai")
    result = query(client, sid, {"predicate": "primary_residence"})["result"]
    assert result["status"] == "conflicting"
    assert len(result["evidence"]) == 2
    message(client, sid, "likes-python")
    message(client, sid, "likes-go")
    graph = client.get(f"/api/sessions/{sid}/graph", params={"predicates": "likes_language"}).json()
    assert {e["object"] for e in graph["edges"]} == {"Python", "Go"}
    assert all(e["state_status"] == "not_applicable" for e in graph["edges"])
    other = session(client)
    assert client.get(f"/api/sessions/{other}/memories").json()["items"] == []


def test_late_old_observation_and_draft_do_not_access_future(client):
    sid = session(client)
    message(client, sid, "residence-shanghai", recorded_at=(now() - timedelta(days=1)).isoformat())
    cutoff = now().isoformat()
    late, _ = message(client, sid, "residence-beijing", recorded_at=(now() - timedelta(days=3)).isoformat())
    prior = next(e for e in late["events"] if e["stage"] == "retrieval")["artifact"]["prior_shared_state"]
    assert prior["value"] == "上海"
    current = query(client, sid, {"predicate": "primary_residence"})["result"]
    assert current["answer"] == "上海"
    old = query(client, sid, {"predicate": "primary_residence", "known_as_of": cutoff}, key="earlier")["result"]
    assert old["answer"] == "上海"
    assert "北京" not in json.dumps(old, ensure_ascii=False)


def test_failed_write_retains_exact_source_and_is_idempotent(client):
    sid = session(client)
    body = {"idempotency_key": "original", "text": "  原始消息\n保留空白。  "}
    response = client.post(f"/api/sessions/{sid}/messages", json=body)
    original = complete(client, response.json()["run_id"])
    duplicate = client.post(f"/api/sessions/{sid}/messages", json=body).json()
    assert duplicate["run_id"] == original["id"]
    assert duplicate["created"] is False
    assert client.get(f"/api/sessions/{sid}/messages").json()["items"][0]["source_text"] == body["text"]


@pytest.mark.parametrize("failure", ["transport", "invalid_json", "budget"])
def test_partial_failure_retry_and_call_budget(tmp_path, failure):
    class FailingChat(FixtureChat):
        def generate(self, messages, schema):
            payload = json.loads(next(m["content"] for m in messages if m["role"] == "user"))
            if "candidate" in payload:
                if failure == "transport":
                    raise ModelCallError("transport_error", retryable=True, category="TimeoutError")
                if failure == "invalid_json":
                    from temporal_memory.providers.base import ChatReply
                    return ChatReply("not-json")
            return super().generate(messages, schema)

    chat = FailingChat("residence-beijing", FIXTURES["residence-beijing"][0])
    with TestClient(create_app(data_dir=tmp_path, allow_live=True, call_limit=1 if failure == "budget" else 12,
                               backend_factory=lambda config: (chat, None))) as client:
        sid = session(client, "live")  # Injected fixture: no network or actual model calls.
        response = client.post(f"/api/sessions/{sid}/messages", json={"idempotency_key": "partial",
                               "text": FIXTURES["residence-beijing"][0]})
        run = complete(client, response.json()["run_id"])
        assert run["status"] == "failed"
        assert run["result"]["error"]["category"] == {"transport": "transport", "invalid_json": "validation", "budget": "budget"}[failure]
        items = client.get(f"/api/sessions/{sid}/memories").json()["items"]
        assert len(items) == 1 and items[0]["storage_actions"] == []
        assert run["result"]["usage"]["chat_calls"] == (1 if failure == "budget" else 3)
        assert run["result"]["usage"]["real_api_calls"] == 0
        assert not any(e["stage"] == "storage" and e["status"] == "completed" for e in run["events"])


def test_server_restart_retains_completed_runs_and_session(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = session(client)
        run, body = message(client, sid, "empty")
    with TestClient(create_app(data_dir=tmp_path)) as client:
        replay = client.get(f"/api/runs/{run['id']}").json()
        assert replay["status"] == "succeeded"
        assert replay["events"] == run["events"]
        duplicate = client.post(f"/api/sessions/{sid}/messages", json=body).json()
        assert duplicate["run_id"] == run["id"] and duplicate["created"] is False


def test_get_graph_parameter_validation(client):
    sid = session(client)
    result = client.get(f"/api/sessions/{sid}/graph", params={"max_hops": "1"})
    assert result.status_code == 200, result.text
    invalid = client.get(f"/api/sessions/{sid}/graph", params={"mode": "strict_history"})
    assert invalid.status_code == 422


def test_unknown_condition_does_not_match_unconditional_observation(client):
    sid = session(client)
    message(client, sid, "residence-beijing")
    answer = query(client, sid, {"predicate": "primary_residence", "condition": "出差期间"})["result"]
    assert answer["status"] == "unknown"
    assert answer["decision"]["resolution"]["value"] is None


def test_processing_event_is_not_published_when_transaction_rolls_back(tmp_path):
    from temporal_memory.api.instrumentation import EventStore
    from temporal_memory.contracts import Episode
    from temporal_memory.contracts.assertions import ProcessingEvent
    events = []
    instant = now()
    with EventStore(tmp_path / "rollback.sqlite3", lambda *args: events.append(args)) as store:
        source = Episode(episode_id="episode", user_id="user", source_type="test", source_text="原文",
                         recorded_at=instant, created_at=instant)
        with store.transaction():
            store.add_episode(source)
        with pytest.raises(RuntimeError, match="forced_rollback"):
            with store.transaction():
                store.add_processing_event(ProcessingEvent(event_id="event", run_id="run", episode_id="episode",
                    user_id="user", occurred_at=instant, phase="applied"))
                raise RuntimeError("forced_rollback")
        assert not events
        assert store.processing_events("user") == ()


def test_live_sse_disconnect_does_not_resubmit_model(tmp_path):
    """Use a real loopback socket: TestClient buffers streams until they finish."""
    import socket
    from threading import Event, Thread
    import httpx
    import uvicorn

    entered, release = Event(), Event()

    class GatedFixture(FixtureChat):
        calls = 0

        def generate(self, messages, schema):
            self.calls += 1
            if self.calls == 1:
                entered.set()
                assert release.wait(10), "test did not release local fixture"
            return super().generate(messages, schema)

    backend = GatedFixture("residence-beijing", FIXTURES["residence-beijing"][0])
    app = create_app(data_dir=tmp_path, allow_live=True, backend_factory=lambda config: (backend, None))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = monotonic() + 10
        while not server.started and monotonic() < deadline:
            sleep(0.01)
        assert server.started
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
            sid = session(client, "live")
            body = {"idempotency_key": "stream", "text": FIXTURES["residence-beijing"][0]}
            rid = client.post(f"/api/sessions/{sid}/messages", json=body).json()["run_id"]
            assert entered.wait(5)
            with client.stream("GET", f"/api/runs/{rid}/events") as response:
                cursor = next(int(line[4:]) for line in response.iter_lines() if line.startswith("id: "))
                assert client.get(f"/api/runs/{rid}").json()["status"] == "running"
            release.set()
            run = complete(client, rid)
            assert run["status"] == "succeeded"
            with client.stream("GET", f"/api/runs/{rid}/events", headers={"Last-Event-ID": str(cursor)}) as response:
                ids = [int(line[4:]) for line in response.iter_lines() if line.startswith("id: ")]
            assert ids == list(range(cursor + 1, len(run["events"]) + 1))
            assert backend.calls == 2
            assert client.post(f"/api/sessions/{sid}/messages", json=body).json()["run_id"] == rid
            assert backend.calls == 2
    finally:
        release.set()
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


def test_presentation_reuses_archive_and_keeps_legacy_read_only(tmp_path):
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    with TestClient(create_app(data_dir=tmp_path, presentation_root=root)) as client:
        catalog = client.get("/api/workbench/catalog")
        assert catalog.status_code == 200
        assert catalog.json()["approved_count"] == 19
        assert client.get("/legacy").status_code == 200
        assert client.post("/api/approval", json={"approved": True}).status_code == 405


def test_canvas_resolutions_match_state_queries_without_appending_decisions(client):
    sid = session(client)
    message(client, sid, "residence-beijing", recorded_at=(now() - timedelta(days=3)).isoformat())
    cutoff = now().isoformat()
    message(client, sid, "residence-shanghai", recorded_at=(now() - timedelta(days=1)).isoformat())
    before = client.get(f"/api/sessions/{sid}/memories").json()["items"]
    count = sum(len(item["recorded_state_decisions"]) for item in before)
    assert all(item["state_resolution"]["value"] == "上海" for item in before)
    older = client.get(f"/api/sessions/{sid}/memories", params={"known_as_of": cutoff}).json()["items"]
    assert len(older) == 1 and older[0]["state_resolution"]["value"] == "北京"
    historical = client.get(f"/api/sessions/{sid}/memories", params={
        "mode": "strict_history", "valid_on": "2026-01-01"}).json()["items"]
    assert all(item["state_resolution"]["status"] == "unknown" for item in historical)
    after = client.get(f"/api/sessions/{sid}/memories").json()["items"]
    assert sum(len(item["recorded_state_decisions"]) for item in after) == count
    detail = client.get(f"/api/sessions/{sid}/memories/{before[0]['id']}")
    assert detail.status_code == 200 and detail.json()["state_resolution"]["value"] == "上海"
