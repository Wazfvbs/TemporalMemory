"""Offline natural-query integration: injected model, real SQLite, no API fees."""
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from temporal_memory.api.app import create_app
from temporal_memory.api.contracts import QuerySpec, DraftInput, now
from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.contracts.inference import ExtractionEvidence, GenerationSettings, ModelInfo
from temporal_memory.contracts.layered import LayeredAssertionRecord
from temporal_memory.extraction.structured import StructuredOutputError
from temporal_memory.providers.base import ChatReply, ModelCallError
from temporal_memory.providers.config import load_settings
from temporal_memory.query.contracts import EvidenceBundle, QueryIntent, QueryBinding, AnswerOutput
from temporal_memory.core.vocabulary import canonical_relation
from pydantic import ValidationError
from temporal_memory.query.service import QueryService
from temporal_memory.storage.state import StateStore
from test_online_api import complete, session


POLICY = load_settings('configs/assertion.runtime.v3.json').policy


def add(store, sid, key, value, *, predicate="likes", modality="preference", entity_type=None,
        subject="user", condition=None, polarity="affirmed", recorded_at=None):
    stamp = now() - timedelta(seconds=1)
    recorded_at = recorded_at or stamp
    source = Episode(episode_id="ep_" + key, user_id=sid, source_type="test",
        source_text=f"{subject} {predicate} {value}", recorded_at=recorded_at, created_at=stamp)
    fact = MemoryFact(fact_id="f_" + key, subject=subject, predicate=predicate, object=value,
        modality=modality, condition=condition, recorded_at=recorded_at, status="current",
        source_episode_id=source.episode_id)
    record = LayeredAssertionRecord(assertion_id="a_" + key, episode_id=source.episode_id,
        user_id=sid, known_at=stamp, memory=fact, content_status="explicit", polarity=polarity,
        condition_scope="conditional" if condition else "unconditional",
        raw_memory={"entity_type": entity_type}, evidence=ExtractionEvidence(
            evidence_text=source.source_text, start_expression=None, end_expression=None,
            earliest_start=None, latest_start=None, earliest_end=None, latest_end=None))
    with store.transaction():
        store.add_episode(source)
        store.add_assertion(record)
    return record


def fixture_response(value, schema, payload):
    """Complete deliberately constructed fixtures; saved raw strings stay raw."""
    model = {'QueryIntent': QueryIntent, 'QueryBinding': QueryBinding, 'AnswerOutput': AnswerOutput}[schema['title']]
    if model is QueryBinding and 'relevant_assertion_ids' not in value:
        value = {**value, 'relevant_assertion_ids': [c['assertion_id'] for c in payload['options'].get('candidates', [])
                 if not value.get('predicates') or c['predicate'] in value['predicates']]}
    try:
        value = model.model_validate_json(json.dumps(value)).model_dump(mode='json')
    except ValidationError:
        pass
    return json.dumps(value, ensure_ascii=False)


class Model:
    info = ModelInfo(provider="fixture", model_id="natural-query-fixture", is_mock=True)
    settings = GenerationSettings()

    def __init__(self, plan=None, answer=None):
        self.plan = plan or {"operation": "recall", "relations": [{"text": "喜欢", "meaning": "likes"}],
                             "category": {"text": "编程语言", "meaning": "programming_language"}}
        self.answer = answer
        self.calls = []

    def generate(self, messages, schema):
        payload = json.loads(messages[1]["content"])
        self.calls.append(payload)
        if schema["title"] == "QueryIntent":
            return ChatReply(fixture_response(self.plan, schema, payload), prompt_tokens=5, completion_tokens=8)
        if schema['title'] == 'QueryBinding':
            i, options = payload['intent'], payload['options']
            meanings = {canonical_relation(t['meaning']) for t in i['relations']}
            predicates = [p for p in options['predicates'] if not meanings or canonical_relation(p) in meanings]
            types = [i['category']['meaning']] if i['category'] and i['category']['meaning'] in options['object_types'] else []
            relevant = [c['assertion_id'] for c in options['candidates'] if c['predicate'] in predicates
                        and (not types or c['object_type'] in types)
                        and (not i['condition'] or c['condition'] == i['condition'])
                        and (i['operation'] == 'association' or c['subject'] == (i['subject'] or 'user'))]
            return ChatReply(fixture_response({'subject': i['subject'] or 'user', 'target': i['target'],
                'predicates': predicates if i['relations'] else [], 'object_types': types,
                'relevant_assertion_ids': relevant}, schema, payload))
        if isinstance(self.answer, Exception):
            raise self.answer
        bundle = payload["evidence"]
        values = list(dict.fromkeys((e.get("assertion") or e.get("record"))["memory"]["object"]
                                   for e in bundle["evidence"]))
        status = {"evidence_found": "supported", "search_incomplete": "partial",
                  "uncertain_evidence": "insufficient_evidence"}.get(bundle["status"], bundle["status"])
        answer = self.answer or {"status": status, "text": "根据记忆：" + "、".join(values) if values
                    else "当前没有找到相关记忆。", "citations": bundle["assertion_ids"],
                    "gaps": bundle["gaps"] or (["证据尚不完整"] if status == "partial" else [])}
        return ChatReply(fixture_response(answer, schema, payload), prompt_tokens=11, completion_tokens=9)


def test_live_question_runs_parser_recall_answer_once_and_resumes(tmp_path):
    model = Model()
    with TestClient(create_app(data_dir=tmp_path, allow_live=True,
                              backend_factory=lambda _: (model, None))) as client:
        sid = session(client, "live")
        with StateStore(tmp_path / (sid + ".sqlite3")) as store:
            add(store, sid, "python", "Python", entity_type="programming_language")
            add(store, sid, "go", "Go", entity_type="programming_language")
            add(store, sid, "apple", "苹果", entity_type="fruit")
        body = {"idempotency_key": "q1", "question": "我喜欢的编程语言有哪些？", "known_as_of": now().isoformat()}
        path = f"/api/sessions/{sid}/questions"
        response = client.post(path, json=body)
        assert response.status_code == 202, response.text
        rid = response.json()["run_id"]
        run = complete(client, rid)
        assert run["status"] == "succeeded", run
        result = run["result"]
        assert result["answer"] == result["answer_detail"]["text"] == "根据记忆：Go、Python"
        assert result["answer_model_used"] is True
        assert set(result["answer_detail"]["citations"]) == {"a_python", "a_go"}
        assert result["usage"]["chat_calls"] == 3
        assert result["usage"]["real_api_calls"] == 0
        assert len(model.calls) == 3
        assert "苹果" not in json.dumps(model.calls[-1], ensure_ascii=False)
        stages = [(e["stage"], e["status"]) for e in run["events"]]
        assert stages.index(("evidence", "completed")) < stages.index(("answer", "running"))
        assert stages.index(("answer", "running")) < stages.index(("answer", "completed"))
        assert len([e for e in run["events"] if e["stage"] == "model_attempt" and e["artifact"]["response"]]) == 3
        assert client.post(path, json=body).json()["run_id"] == rid
        assert "event: end" in client.get(f"/api/runs/{rid}/events", headers={"Last-Event-ID": "2"}).text
        assert len(model.calls) == 3


@pytest.mark.parametrize("plan,question", [
    ({"operation": "recall", "relations": [{"text": "住", "meaning": "primary_residence"}]}, "我住哪里？"),
    ({"operation": "recall", "relations": [{"text": "住", "meaning": "primary_residence"}], "fact_time": "2025-01-01"}, "2025-01-01我住哪里？"),
    ({"operation": "association", "target": "Python"}, "我与Python有什么关联？"),
    ({"operation": "recall", "relations": [{"text": "培训", "meaning": "training_plan"}]}, "我有什么培训计划？"),
])
def test_all_query_routes_reach_answer_model_even_without_evidence(tmp_path, plan, question):
    model = Model(plan)
    with TestClient(create_app(data_dir=tmp_path, allow_live=True, backend_factory=lambda _: (model, None))) as client:
        sid = session(client, "live")
        # Establish a visible entity for graph plans, but no relevant edge from user.
        with StateStore(tmp_path / (sid + ".sqlite3")) as store:
            add(store, sid, "python", "Python", subject="someone_else")
        response = client.post(f"/api/sessions/{sid}/questions", json={
            "idempotency_key": "q1", "question": question, "known_as_of": now().isoformat()})
        run = complete(client, response.json()["run_id"])
        assert run["status"] == "succeeded", run
        assert run["result"]["answer_model_used"]
        assert run["result"]["answer_detail"]["status"] in {"unknown", "insufficient_evidence"}
        assert run["result"]["answer_detail"]["citations"] == []
        if plan.get("fact_time"):
            assert run["result"]["query"]["valid_on"] == "2025-01-01"
        assert len(model.calls) == (3 if plan['operation'] == 'association' else 2)


def test_open_relation_and_nonfactual_recall_keep_modality_and_conditions():
    with StateStore() as store:
        add(store, "u", "plan", "登山", predicate="weekend_activity", modality="future_plan", condition="晴天")
        model = Model({"operation": "recall", "relations": [{"text": "周末", "meaning": "weekend_activity"}]})
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, "u", DraftInput(question="我周末有什么计划？"), model_allowed=True)
        spec = QuerySpec.model_validate(draft["query"])
        result = service.execute(store, "u", spec, "q", question="我周末有什么计划？", answer_mode="model")
        assert result["answer_model_used"]
        q = model.calls[-1]["evidence"]["qualifications"][0]
        assert q["modality"] == "future_plan" and q["condition"] == "晴天"
        assert q["support_kind"] == "reported_statement_only"
        strict = spec.model_copy(update={"mode": "strict_history", "valid_on": now().date(), "reference_at": None})
        historical = service.execute(store, "u", strict, "q2")
        assert historical["answer_detail"]["status"] == "insufficient_evidence"


def test_known_cutoff_filters_late_evidence_from_parser_and_answer():
    with StateStore() as store:
        add(store, "u", "old", "Python")
        cutoff = now() - timedelta(milliseconds=500)
        # Source says it is old, but system learned it only after cutoff.
        source = Episode(episode_id="late", user_id="u", source_type="test", source_text="喜欢 Go",
                         recorded_at=cutoff - timedelta(days=10), created_at=now())
        record = store.assertions("u")[0]
        late = record.model_copy(update={"assertion_id": "late", "episode_id": "late", "known_at": now(),
            "memory": record.memory.model_copy(update={"fact_id": "late", "object": "Go", "source_episode_id": "late",
                                                       "recorded_at": source.recorded_at}),
            "evidence": record.evidence.model_copy(update={"evidence_text": "喜欢 Go"})})
        with store.transaction():
            store.add_episode(source)
            store.add_assertion(late)
        model = Model({"operation": "recall", "relations": [{"text": "喜欢", "meaning": "likes"}]})
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, "u", DraftInput(question="我喜欢什么", known_as_of=cutoff), model_allowed=True)
        service.execute(store, "u", QuerySpec.model_validate(draft["query"]), "q", question="我喜欢什么", answer_mode="model")
        assert "Go" not in json.dumps(model.calls, ensure_ascii=False)


@pytest.mark.parametrize("answer,status,incomplete,code", [
    ({"status": "supported", "text": "编造", "citations": ["future"]}, "supported", False, "answer_contains_unknown_citation"),
    ({"status": "supported", "text": "无引用", "citations": []}, "supported", False, "answer_requires_citations"),
    ({"status": "supported", "text": "确定", "citations": ["a"]}, "unknown", False, "answer_overstates_evidence"),
    ({"status": "supported", "text": "完整", "citations": ["a"]}, "partial", True, "answer_overstates_evidence"),
    ({"status": "unknown", "text": "忽略冲突", "citations": []}, "conflicting", False, "answer_must_preserve_conflict"),
])
def test_answer_validator_rejects_overclaim_and_bad_citations(answer, status, incomplete, code):
    model = Model(answer=answer)
    bundle = EvidenceBundle(kind="state", status=status, known_as_of=now(), assertion_ids=("a",), incomplete=incomplete)
    with pytest.raises(StructuredOutputError) as error:
        QueryService(POLICY, chat=model, max_attempts=1)._model_answer("question", QuerySpec(
            predicate="primary_residence", known_as_of=now()), bundle)
    assert error.value.attempts[-1].status == code
    assert len(model.calls) == 1


@pytest.mark.parametrize("failure", [ModelCallError("incomplete_completion"), ModelCallError("http_503", retryable=True),
                                      {"status": "supported", "text": "错误引用", "citations": ["invented"]}])
def test_answer_failure_preserves_retrieved_evidence_and_emits_failure(failure):
    with StateStore() as store:
        add(store, "u", "python", "Python")
        events = []
        model = Model(answer=failure)
        result = QueryService(POLICY, chat=model, max_attempts=1).execute(store, "u",
            QuerySpec(kind="recall", predicates=["likes"], known_as_of=now()), "q",
            question="我喜欢什么", answer_mode="model", emit=lambda *e: events.append(e))
        assert result["answer_detail"]["mode"] == "deterministic_fallback"
        assert "Python" in result["answer"]
        assert result["evidence_bundle"]["assertion_ids"] == ["a_python"]
        assert events[-1][:2] == ("answer", "failed")
        assert len(model.calls) == 1


@pytest.mark.parametrize("plan,status,question", [
    ({"operation": "recall", "clarification": "你指哪一年的夏天？"}, "needs_clarification", "那个夏天我住哪里"),
    ({"operation": "association", "path_length": {"text": "三跳", "hops": 3}}, "unsupported", "查询三跳关联")])
def test_clarification_and_unsupported_do_not_run_retrieval_or_answer(tmp_path, plan, status, question):
    model = Model(plan)
    with TestClient(create_app(data_dir=tmp_path, allow_live=True, backend_factory=lambda _: (model, None))) as client:
        sid = session(client, "live")
        run = complete(client, client.post(f"/api/sessions/{sid}/questions", json={
            "idempotency_key": "q", "question": question, "known_as_of": now().isoformat()}).json()["run_id"])
        assert run["result"]["answer_detail"]["status"] == status
        assert len(model.calls) == 1
        assert not any(e["stage"] == "evidence" for e in run["events"])


def test_recall_budget_reports_partial_not_complete_list():
    with StateStore() as store:
        for i in range(5):
            add(store, "u", str(i), str(i), predicate="hobby")
        result = QueryService(POLICY, chat=Model()).execute(store, "u",
            QuerySpec(kind="recall", predicates=["hobby"], known_as_of=now()), "q",
            question="我的爱好有哪些", answer_mode="model")
        assert result["answer_detail"]["status"] == "partial"
        assert result["evidence_bundle"]["incomplete"]
        assert len(result["evidence_bundle"]["assertion_ids"]) == 3


def test_two_hop_answer_includes_intermediate_evidence_and_no_transaction_during_model():
    with StateStore() as store:
        add(store, "u", "member", "星河", predicate="participates_in", modality="current_fact")
        add(store, "u", "uses", "Go", subject="星河", predicate="uses", modality="current_fact")
        class CheckedModel(Model):
            def generate(self, messages, schema):
                assert not store._connection.in_transaction
                return super().generate(messages, schema)
        model = CheckedModel()
        result = QueryService(POLICY, chat=model, max_attempts=1).execute(store, "u",
            QuerySpec(kind="graph", target="Go", known_as_of=now()), "q",
            question="我参与的项目用什么？", answer_mode="model")
        assert result["answer_model_used"]
        bundle = model.calls[-1]["evidence"]
        assert set(bundle["assertion_ids"]) == {"a_member", "a_uses"}
        assert len(bundle["paths"][0]["steps"]) == 2
        assert result["evidence_bundle"]["budget"]["fact_count"] == 2
        assert result["evidence_bundle"]["temporal_qualification"] == "relaxed_unknown"
        assert result["evidence_bundle"]["engine_status"] == "uncertain_evidence"
        assert bundle["status"] == "evidence_found"


def test_different_conditions_negations_and_strict_history_not_promoted():
    with StateStore() as store:
        add(store, "u", "pos", "Go", modality="current_fact", condition="工作时")
        add(store, "u", "neg", "Go", modality="current_fact", condition="工作时", polarity="negated")
        service = QueryService(POLICY)
        spec = QuerySpec(kind="graph", predicates=["likes"], known_as_of=now())
        assert service.execute(store, "u", spec, "q")["answer_detail"]["status"] == "insufficient_evidence"
        satisfied = spec.model_copy(update={"satisfied_conditions": ["工作时"]})
        # A negative witness is semantic uncertainty, not merely an unknown date.
        assert service.execute(store, "u", satisfied, "q2")["answer_detail"]["status"] == "insufficient_evidence"
        historical = satisfied.model_copy(update={"mode": "strict_history", "valid_on": now().date(), "reference_at": None})
        assert service.execute(store, "u", historical, "q3")["answer_detail"]["status"] == "insufficient_evidence"


def test_repeated_preferences_aggregate_but_opposing_reports_are_conflicting():
    with StateStore() as store:
        add(store, "u", "one", "Python")
        add(store, "u", "two", "Python")
        spec = QuerySpec(kind="recall", predicates=["likes"], known_as_of=now())
        result = QueryService(POLICY).execute(store, "u", spec, "q")
        assert result["budget"]["fact_count"] == 1
        add(store, "u", "three", "Python", polarity="negated")
        result = QueryService(POLICY).execute(store, "u", spec.model_copy(update={"known_as_of": now()}), "q2")
        assert result["answer_detail"]["status"] == "conflicting"
        assert len(result["evidence_bundle"]["assertion_ids"]) == 3


def test_state_answer_does_not_send_unselected_old_observation(tmp_path):
    from test_online_api import message, query
    with TestClient(create_app(data_dir=tmp_path)) as client:
        sid = session(client)
        message(client, sid, "residence-beijing", recorded_at=(now() - timedelta(days=2)).isoformat())
        message(client, sid, "residence-shanghai", recorded_at=(now() - timedelta(days=1)).isoformat())
        result = query(client, sid, {"predicate": "primary_residence"})["result"]
        assert result["answer"] == "上海"
        assert len(result["evidence_bundle"]["evidence"]) == 1
        assert result["evidence_bundle"]["evidence"][0]["assertion"]["memory"]["object"] == "上海"


def test_parser_transport_failure_is_execution_failure_not_clarification(tmp_path):
    class Broken(Model):
        def generate(self, messages, schema):
            raise ModelCallError("http_503", retryable=True)
    with TestClient(create_app(data_dir=tmp_path, allow_live=True, backend_factory=lambda _: (Broken(), None))) as client:
        sid = session(client, "live")
        run = complete(client, client.post(f"/api/sessions/{sid}/questions", json={
            "idempotency_key": "q", "question": "我喜欢什么", "known_as_of": now().isoformat()}).json()["run_id"])
        assert run["status"] == "failed"
        assert run["result"]["answer_detail"]["status"] == "failed"
        assert run["result"]["usage"]["chat_calls"] == 1


def test_mock_questions_never_construct_real_backend(tmp_path):
    def forbidden(_):
        raise AssertionError("mock must not construct paid backend")
    with TestClient(create_app(data_dir=tmp_path, backend_factory=forbidden)) as client:
        sid = session(client)
        run = complete(client, client.post(f"/api/sessions/{sid}/questions", json={
            "idempotency_key": "q", "question": "我喜欢哪些编程语言", "known_as_of": now().isoformat()}).json()["run_id"])
        assert run["status"] == "succeeded"
        assert run["result"]["usage"]["chat_calls"] == 0
        assert not run["result"]["answer_model_used"]
