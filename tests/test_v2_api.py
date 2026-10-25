"""Fourth batch: isolated workbench-v2 HTTP, runs and SSE events."""
from datetime import datetime, timezone
import json

from fastapi.testclient import TestClient

from temporal_memory.api.app import create_app


NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc).isoformat()


def assertion(key, text, relation="likes", value="Python", kind="literal", subject="me", modality="preference"):
    return {"key": key, "subject": {"name": subject, "entity_type": "person"},
            "relation": relation, "object": {"value": value, "kind": kind},
            "modality": modality, "polarity": "affirmed", "condition": {"status": "unconditional"},
            "evidence_text": text, "intent": "assert"}


def create(client):
    response = client.post("/api/v2/sessions", json={"title": "v2", "mode": "mock"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_v2_mock_write_query_graph_and_event_resume(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = create(client)
        write_body = {
            "idempotency_key": "message-1", "text": "I like Python.", "message_at": NOW, "known_at": NOW,
            "assertions": [assertion("a", "I like Python.")]}
        write = client.post(f"/api/v2/sessions/{sid}/messages", json=write_body)
        assert write.status_code == 202, write.text
        rid = write.json()["run_id"]
        duplicate = client.post(f"/api/v2/sessions/{sid}/messages", json=write_body)
        assert duplicate.status_code == 202 and duplicate.json()["run_id"] == rid
        run = client.get(f"/api/v2/runs/{rid}").json()
        assert run["status"] == "succeeded", json.dumps(run, ensure_ascii=False)
        assert [event["seq"] for event in run["events"]] == list(range(1, len(run["events"]) + 1))

        draft = client.post(f"/api/v2/sessions/{sid}/query-drafts", json={
            "question": "what do I like?", "subject": "me", "relation": "likes"})
        assert draft.status_code == 200 and draft.json()["status"] == "ready"

        query_body = {"idempotency_key": "query-1", "question": "what do I like?", "subject": "me", "relation": "likes"}
        query = client.post(f"/api/v2/sessions/{sid}/queries", json=query_body)
        assert query.status_code == 202
        qrun = client.get(f"/api/v2/runs/{query.json()['run_id']}").json()
        assert qrun["status"] == "succeeded" and qrun["result"]["status"] == "answered"
        assert qrun["result"]["answer"] == "Python"
        query_duplicate = client.post(f"/api/v2/sessions/{sid}/queries", json=query_body)
        assert query_duplicate.status_code == 202 and query_duplicate.json()["run_id"] == query.json()["run_id"]

        stream = client.get(f"/api/v2/runs/{rid}/events", headers={"Last-Event-ID": "2"})
        assert stream.status_code == 200 and "id: 3" in stream.text and "event: end" in stream.text
        graph = client.get(f"/api/v2/sessions/{sid}/graph", params={"subject": "me", "relation": "likes"})
        assert graph.status_code == 200 and graph.json()["protocol"] == "workbench-v2-graph"
        assert graph.json()["edges"][0]["label"] == "likes"


def test_v2_retain_source_when_structured_model_output_is_missing(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = create(client)
        response = client.post(f"/api/v2/sessions/{sid}/messages", json={"text": "I like an unknown thing."})
        assert response.status_code == 202
        run = client.get(f"/api/v2/runs/{response.json()['run_id']}").json()
        assert run["status"] == "failed"
        assert run["result"]["category"] == "model_required"
        assert run["result"]["message_retained"] is True
        assert any(event["stage"] == "source_saved" for event in run["events"])


def test_v2_two_hop_graph_projection_uses_structured_records(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = create(client)
        for body in (
            {"text": "I use Project.", "assertions": [assertion("a", "I use Project.", "uses", "Project", "entity", "me", "fact")]},
            {"text": "Project uses Python.", "assertions": [assertion("b", "Project uses Python.", "uses", "Python", "entity", "Project", "fact")]},
        ):
            response = client.post(f"/api/v2/sessions/{sid}/messages", json=body)
            assert response.status_code == 202 and response.json()["status"] == "succeeded"
        query = client.post(f"/api/v2/sessions/{sid}/queries", json={
            "question": "association", "subject": "me", "relation": "uses", "target": "Python"})
        run = client.get(f"/api/v2/runs/{query.json()['run_id']}").json()
        # The HTTP adapter exposes the stable query result and source evidence;
        # the graph endpoint independently exposes the same stored edges.
        assert run["status"] == "succeeded"
        graph = client.get(f"/api/v2/sessions/{sid}/graph").json()
        assert len(graph["edges"]) == 2

