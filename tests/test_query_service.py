"""Query-service contracts over the existing local state and graph engines."""

import json
from datetime import datetime, timezone
from time import monotonic, sleep

from fastapi.testclient import TestClient

from temporal_memory.api.app import create_app
from temporal_memory.api.contracts import now
from temporal_memory.api.mock import FIXTURES
from temporal_memory.api.contracts import QuerySpec
from temporal_memory.contracts.inference import GenerationSettings, ModelInfo
from temporal_memory.providers.base import ChatReply
from temporal_memory.query.contracts import EvidenceBundle
from temporal_memory.query.eligibility import qualify_result
from temporal_memory.query.service import QueryService


def _complete(client, run_id):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in {"succeeded", "failed", "interrupted"}:
            return run
        sleep(0.01)
    raise AssertionError("query run did not finish")


def _session(client):
    response = client.post("/api/sessions", json={"title": "query contract", "mode": "mock"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _message(client, sid, fixture, key):
    response = client.post(f"/api/sessions/{sid}/messages", json={
        "idempotency_key": key, "fixture_id": fixture, "text": FIXTURES[fixture][0],
    })
    assert response.status_code == 202, response.text
    run = _complete(client, response.json()["run_id"])
    assert run["status"] == "succeeded", json.dumps(run, ensure_ascii=False)


def _query(client, sid, spec, key):
    response = client.post(f"/api/sessions/{sid}/queries", json={
        "idempotency_key": key, "confirmed": True,
        "query": {"known_as_of": now().isoformat(), **spec},
    })
    assert response.status_code == 202, response.text
    run = _complete(client, response.json()["run_id"])
    assert run["status"] == "succeeded", json.dumps(run, ensure_ascii=False)
    return run["result"]


def test_query_service_normalizes_state_evidence_bundle(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = _session(client)
        _message(client, sid, "residence-beijing", "residence")
        result = _query(client, sid, {"predicate": "primary_residence"}, "state")

    assert result["query_protocol"] == "query-service-v2"
    bundle = result["evidence_bundle"]
    assert bundle["protocol"] == "evidence-bundle-v1"
    assert bundle["assertion_ids"]
    assert bundle["episode_ids"]
    assert result["answer_detail"]["protocol"] == "answer-v1"
    assert result["answer_detail"]["status"] == "supported"
    assert result["answer_detail"]["engine_status"] == "supported"
    assert result["answer_detail"]["citations"] == bundle["assertion_ids"]


def test_query_service_normalizes_graph_projection_evidence(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = _session(client)
        _message(client, sid, "project-member", "member")
        _message(client, sid, "project-language", "language")
        result = _query(client, sid, {"kind": "graph", "target": "Python"}, "graph")

    assert result["query_protocol"] == "query-service-v2"
    bundle = result["evidence_bundle"]
    # Graph evidence is nested in the browse projection as GraphInput.record;
    # it must still be available to the answer contract and citations.
    assert bundle["evidence"]
    assert bundle["assertion_ids"]
    assert bundle["paths"]
    assert result["answer_detail"]["status"] == "supported"
    assert result["answer_detail"]["engine_status"] == "evidence_found"
    assert result["temporal_qualification"] == "relaxed_unknown"
    assert "temporal_bounds_unverified" in result["evidence_bundle"]["gaps"]
    assert set(bundle["assertion_ids"]) >= {
        aid for path in bundle["paths"] for aid in path["assertion_ids"]
    }


def test_model_answer_is_limited_to_bundle_citations():
    class AnswerFixture:
        info = ModelInfo(provider="fixture", model_id="query-answer", is_mock=True)
        settings = GenerationSettings()

        def generate(self, messages, schema):
            return ChatReply(json.dumps({
                "status": "supported", "text": "Python", "citations": ["a1"], "gaps": [],
            }))

    cutoff = datetime.now(timezone.utc)
    spec = QuerySpec(kind="graph", known_as_of=cutoff)
    bundle = EvidenceBundle(kind="graph", status="evidence_found", known_as_of=cutoff,
                            assertion_ids=("a1",), evidence=({"record": {"assertion_id": "a1"},
                                "source": {"source_text": "Python"}},))
    answer = QueryService(None, chat=AnswerFixture(), max_attempts=1)._model_answer("what?", spec, bundle)
    assert answer["model_used"] is True
    assert answer["citations"] == ["a1"]


def test_language_question_variants_are_direct_queries_not_entity_targets(tmp_path):
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = _session(client)
        for question in ("我喜欢的编程语言？", "此时已知喜欢的编程语言有哪些？"):
            response = client.post(f"/api/sessions/{sid}/query-drafts", json={"question": question})
            draft = response.json()
            assert draft["status"] == "needs_confirmation"
            assert draft["auto_execute"] is True
            assert draft["query"]["predicates"] == ["likes_language"]
            assert draft["query"]["target"] is None

        unsupported = client.post(f"/api/sessions/{sid}/query-drafts", json={
            "question": "帮我随便看看记忆",
        }).json()
        assert unsupported["status"] == "needs_input"
        assert unsupported["query"] is None
        assert unsupported["auto_execute"] is False


def test_temporal_qualification_keeps_explicit_history_strict():
    result = {"kind": "graph", "status": "uncertain_evidence", "result": {
        "paths": [{"status": "uncertain", "temporal_status": "unknown",
                   "condition_status": "supported", "steps": [{"edge_id": "e1"}],
                   "assertion_ids": ["a1"], "episode_ids": ["ep1"],
                   "budget": {"fact_count": 1, "assertion_count": 1, "source_chars": 1}, "reasons": []}],
        "incomplete": False}, "graph": {"edges": [{"id": "e1", "state_status": "not_applicable",
        "temporal_status": "unknown", "condition_status": "supported"}]}}
    strict = QuerySpec(kind="graph", mode="strict_history", valid_on="2026-05-13",
                       known_as_of=now())
    assert qualify_result(result, strict)["status"] == "uncertain_evidence"
