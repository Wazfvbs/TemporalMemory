"""Stage C regression: controlled models, persisted observations, no APIs."""

import copy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import pytest

from temporal_memory.contracts import Episode, MemoryFact, RelationAssessment, SemanticAnalysis, UpdateAction
from temporal_memory.contracts.inference import ExtractionEvidence
from temporal_memory.evaluation.experiment import EvidenceRecord, answer_case, records_at
from temporal_memory.evaluation.inputs import ModelQuery, QueryCase, VisibleEvent
from temporal_memory.evaluation.protocol import parse_query
from temporal_memory.evaluation.runner import QueryPrediction, QueryReply
from temporal_memory.evaluation.unknown import audit_unknown_explanation, explain_unknown
from temporal_memory.extraction.llm import LLMExtractor, LLMSemanticAnalyzer
from temporal_memory.extraction.pipeline import ModelMemoryPipeline, PipelineError
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError
from temporal_memory.providers import MockChatBackend, ModelCallError


ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 9, 20, 10, tzinfo=timezone.utc)


def memory(**changes):
    return dict(subject="user", predicate="work_city", object="苏州", modality="current_fact", condition=None,
                evidence_text="从2026年9月1日起，我已经在苏州工作。", start_expression="2026年9月1日",
                end_expression=None, uncertain=False) | changes


def packet(*memories):
    return json.dumps({"memories": memories}, ensure_ascii=False)


def analysis(**changes):
    return json.dumps(dict(intent="assert", retain=True, uncertain=False, target_fact_id=None,
                           evidence_text=None, relations=[]) | changes, ensure_ascii=False)


def episode(text, episode_id="e", at=AT):
    return Episode(episode_id=episode_id, user_id="u1", source_type="mock", source_text=text, recorded_at=at, created_at=at)


@pytest.mark.parametrize("mode,text,condition,uncertain", [
    ("current_fact", "从2026年9月1日起，我在苏州工作。", None, False),
    ("current_plan", "从2026年9月1日起，我打算在苏州工作，但尚未落实。", None, False),
    ("future_plan", "我计划从2026年9月1日起在苏州工作。", None, False),
    ("current_plan", "如果通过审批，从2026年9月1日起我计划在苏州工作。", "通过审批", False),
    ("current_fact", "也许从2026年9月1日起我在苏州工作。", None, True),
    ("current_fact", "从2026年9月1日起我没有在苏州工作。", None, True),
])
def test_fact_plan_condition_hypothesis_and_negation_stay_distinct(mode, text, condition, uncertain):
    raw = memory(modality=mode, evidence_text=text, condition=condition, uncertain=uncertain)
    backend = MockChatBackend([packet(raw)])
    result = LLMExtractor(StructuredGenerator(backend), {"work_city": "工作城市"}).extract(episode(text))
    candidate = result.candidates[0]
    assert (candidate.fact.modality, candidate.fact.condition, candidate.uncertain) == (mode, condition, uncertain)


def test_past_date_without_intent_is_rejected_then_model_may_recover():
    wrong = memory(modality="current_plan")
    correct = memory()
    raw_before = copy.deepcopy(wrong)
    backend = MockChatBackend([packet(wrong), packet(correct)])
    result = LLMExtractor(StructuredGenerator(backend), {"work_city": "工作城市"}).extract(episode(correct["evidence_text"]))
    assert [a.status for a in result.attempts] == ["plan_without_intent_evidence", "valid"]
    assert result.candidates[0].fact.modality == "current_fact" and wrong == raw_before
    assert result.attempts[0].response_sha256 == sha256(packet(wrong).encode()).hexdigest()
    assert "事实" in backend.calls[1][-1]["content"]


def test_persistent_wrong_plan_causes_atomic_rejection(manager):
    wrong = memory(modality="current_plan")
    generator = StructuredGenerator(MockChatBackend([packet(wrong), packet(wrong)]))
    service = ModelMemoryPipeline(manager, LLMExtractor(generator, {"work_city": "工作城市"}), LLMSemanticAnalyzer(generator))
    with pytest.raises(PipelineError) as exc:
        service.process(episode(wrong["evidence_text"]), processed_at=AT)
    assert len(exc.value.attempts) == 2
    assert manager.store.list_episodes("u1") == () and manager.store.list_outcomes("u1") == ()


def test_model_retry_correct_fact_can_supersede_without_relaxing_policy(manager, request_factory):
    first = request_factory("before", modality="current_fact")
    manager.ingest(first)
    text = "从2026年10月16日起，我已经主要研究CV。"
    raw = memory(predicate="primary_research_direction", object="CV", evidence_text=text, start_expression="2026年10月16日")
    backend = MockChatBackend([packet(raw | {"modality": "current_plan"}), packet(raw), analysis(
        intent="replace", target_fact_id=first.candidate.fact_id, evidence_text=text,
        relations=[{"fact_id": first.candidate.fact_id, "relation": "contradictory"}])])
    generator = StructuredGenerator(backend)
    service = ModelMemoryPipeline(manager, LLMExtractor(generator, {"primary_research_direction": "主要研究方向"}),
                                  LLMSemanticAnalyzer(generator, manager.policy.config))
    source = episode(text, "changed", datetime(2026, 10, 20, tzinfo=timezone.utc))
    outcome = service.process(source, processed_at=source.recorded_at)[0]
    assert outcome.event.action is UpdateAction.SUPERSEDE
    old = next(f for f in manager.store.list_latest("u1") if f.fact_id == first.candidate.fact_id)
    assert old.valid_to == date(2026, 10, 15)
    assert len(manager.store.history(first.candidate.fact_id)) == 2


@pytest.mark.parametrize("uncertain,condition", [(False, "获批后"), (True, None)])
def test_conditional_plan_or_hypothesis_cannot_replace_fact(manager, request_factory, uncertain, condition):
    first = request_factory("before", modality="current_fact")
    manager.ingest(first)
    text = "如果获批，我计划从2026年10月16日起研究CV。"
    raw = memory(predicate="primary_research_direction", object="CV", modality="current_plan", condition=condition,
                 uncertain=uncertain, evidence_text=text, start_expression="2026年10月16日")
    generator = StructuredGenerator(MockChatBackend([packet(raw), analysis(intent="replace", target_fact_id=first.candidate.fact_id,
        evidence_text=text, relations=[{"fact_id": first.candidate.fact_id, "relation": "contradictory"}])]))
    service = ModelMemoryPipeline(manager, LLMExtractor(generator, {"primary_research_direction": "方向"}), LLMSemanticAnalyzer(generator))
    source = episode(text, "planned", datetime(2026, 10, 20, tzinfo=timezone.utc))
    assert service.process(source, processed_at=source.recorded_at)[0].event.action is UpdateAction.CONFIRM
    assert len(manager.store.history(first.candidate.fact_id)) == 1


def test_future_date_alone_is_not_automatically_reclassified():
    raw = memory(modality="future_plan", evidence_text="2027年1月1日起，我在苏州工作。", start_expression="2027年1月1日")
    result = LLMExtractor(StructuredGenerator(MockChatBackend([packet(raw)])), {"work_city": "城市"}).extract(episode(raw["evidence_text"]))
    assert result.candidates[0].fact.modality == "future_plan"


def test_past_boundary_without_clear_realization_does_not_prove_fact():
    # A changed arrangement can be an intention. Lack of a keyword is not proof
    # of realization, and previously verified plan updates must remain possible.
    text = "从2026年9月1日起，我把工作安排改为苏州。"
    raw = memory(modality="current_plan", evidence_text=text)
    result = LLMExtractor(StructuredGenerator(MockChatBackend([packet(raw)])), {"work_city": "城市"}).extract(episode(text))
    assert result.candidates[0].fact.modality == "current_plan"


@pytest.mark.parametrize("relation,uncertain,expected", [
    ("different", False, UpdateAction.COEXIST),
    ("complementary", False, UpdateAction.CONFIRM),
    ("equivalent", False, UpdateAction.CONFIRM),
    ("contradictory", False, UpdateAction.CONFIRM),
    ("unknown", False, UpdateAction.CONFIRM),
    ("different", True, UpdateAction.CONFIRM),
])
def test_multivalue_compatibility_and_true_conflict_are_paired(manager, request_factory, relation, uncertain, expected):
    first = request_factory("tea", predicate="interest", object="茶", modality="preference", valid_from=None)
    manager.ingest(first)
    second = request_factory("coffee", offset=1, predicate="interest", object="咖啡", modality="preference", valid_from=None,
        analysis=SemanticAnalysis(uncertain=uncertain, relations=(RelationAssessment(fact_id=first.candidate.fact_id, relation=relation),)))
    outcome = manager.ingest(second)
    assert outcome.event.action is expected
    assert len(manager.accepted("u1")) == (2 if expected is UpdateAction.COEXIST else 1)


def test_single_value_different_does_not_bypass_exclusivity(manager, request_factory):
    first = request_factory("old", modality="current_fact")
    manager.ingest(first)
    candidate = request_factory("new", offset=1, object="CV", modality="current_fact",
        analysis=SemanticAnalysis(relations=(RelationAssessment(fact_id=first.candidate.fact_id, relation="different"),)))
    assert manager.ingest(candidate).event.action is UpdateAction.CONFIRM


def test_relation_prompt_receives_cardinality_and_preserves_complementary(manager, request_factory):
    peer = request_factory("tea", predicate="interest", object="茶", modality="preference", valid_from=None).candidate
    candidate = request_factory("coffee", predicate="interest", object="咖啡", modality="preference", valid_from=None).candidate
    backend = MockChatBackend([analysis(relations=[{"fact_id": peer.fact_id, "relation": "complementary"}])])
    analyzer = LLMSemanticAnalyzer(StructuredGenerator(backend), manager.policy.config)
    result, _ = analyzer.analyze(episode("我喜欢茶，也喜欢咖啡"), candidate, (peer,))
    assert result.relations[0].relation == "complementary"
    payload = json.loads(backend.calls[0][1]["content"])
    assert payload["predicate_cardinality"]["multi_valued"] == ["interest"]
    assert "同一断言" in backend.calls[0][0]["content"]


@pytest.mark.parametrize("failed,field", [
    (memory(evidence_text="编造的原文"), "memories.0.evidence_text"),
    (memory(object="苏"), None),
    (memory(object="Suzhou"), "memories.0.object"),
    (memory(start_expression="2026-09-01"), "memories.0.start_expression"),
])
def test_grounding_stays_strict_and_records_failed_field(failed, field):
    backend = MockChatBackend([packet(failed), packet(memory())])
    result = LLMExtractor(StructuredGenerator(backend), {"work_city": "工作城市"}).extract(episode(memory()["evidence_text"]))
    if field is None:  # An actual original substring remains acceptable.
        assert len(result.attempts) == 1
    else:
        assert result.attempts[0].validation_field == field
        assert len(result.attempts) == 2
        assert packet(failed) not in backend.calls[1][-1]["content"]


def test_truncation_does_not_repeat_same_output_budget():
    backend = MockChatBackend([ModelCallError("incomplete_completion", retryable=True), packet(memory())])
    with pytest.raises(StructuredOutputError) as exc:
        LLMExtractor(StructuredGenerator(backend), {"work_city": "城市"}).extract(episode(memory()["evidence_text"]))
    assert len(backend.calls) == 1 and exc.value.attempts[0].status == "incomplete_completion"


def test_retryable_transport_error_still_has_bounded_retry():
    backend = MockChatBackend([ModelCallError("transport_error", retryable=True), packet(memory())])
    result = LLMExtractor(StructuredGenerator(backend), {"work_city": "城市"}).extract(episode(memory()["evidence_text"]))
    assert len(backend.calls) == len(result.attempts) == 2


def make_query(events, *, at=AT, day=date(2026, 8, 20)):
    return ModelQuery(query_type="BITEMPORAL_STATE", question="截至今天，2026年8月20日的主要研究方向？",
                      valid_at=day, known_as_of=at, available_evidence=tuple(events))


def add_context(manager, request_factory):
    first = request_factory("old", modality="current_fact", valid_from=date(2026, 1, 1), valid_to=date(2026, 7, 31),
                            source_text="方向是NLP")
    manager.ingest(first)
    second = request_factory("new", offset=1, object="CV", modality="current_fact", valid_from=None,
        source_text="现在方向是CV", analysis=SemanticAnalysis(intent="replace", target_fact_id=first.candidate.fact_id,
            evidence_text="现在方向是CV", relations=(RelationAssessment(fact_id=first.candidate.fact_id, relation="contradictory"),)))
    second = second.model_copy(update={"extraction_evidence": ExtractionEvidence(evidence_text=second.episode.source_text)})
    assert manager.ingest(second).event.action is UpdateAction.CONFIRM
    at = second.processed_at
    events = [VisibleEvent(event_id=r.episode.episode_id, recorded_at=r.episode.recorded_at, text=r.episode.source_text) for r in (first, second)]
    q = make_query(events, at=at)
    return first, second, q


def test_unknown_cites_known_observations_and_pending_without_promoting(manager, request_factory):
    first, second, q = add_context(manager, request_factory)
    from temporal_memory.evaluation.protocol import QuerySpec
    spec = QuerySpec(operation="scalar", predicate="primary_research_direction", subject="user")
    before = manager.store.list_latest("u1")
    result = explain_unknown(manager.store, "u1", q, spec, (), records_at(manager.store, "u1", q), fact_budget=3, context_chars=8000)
    assert set(result["event_ids"]) == {first.episode.episode_id, second.episode.episode_id}
    assert {r["role"] for r in result["known_evidence"]} == {"accepted_fact", "pending_assertion"}
    assert result["category"] == "insufficient_evidence"
    assert "no_accepted_interval_proves_requested_date" in result["gaps"]
    assert manager.store.list_latest("u1") == before
    audit_unknown_explanation(result, q, spec, manager.store, "u1", all_records=records_at(manager.store, "u1", q),
                              selected=(), fact_budget=3, context_chars=8000)
    bad = copy.deepcopy(result)
    bad["event_ids"].append("future")
    with pytest.raises(ValueError, match="persisted"):
        audit_unknown_explanation(bad, q, spec, manager.store, "u1", all_records=records_at(manager.store, "u1", q),
                                  selected=(), fact_budget=3, context_chars=8000)


@pytest.mark.parametrize("fact_budget,chars", [(1, 8000), (3, 2)])
def test_unknown_context_cannot_exceed_evidence_budget(manager, request_factory, fact_budget, chars):
    _, _, q = add_context(manager, request_factory)
    from temporal_memory.evaluation.protocol import QuerySpec
    spec = QuerySpec(operation="scalar", predicate="primary_research_direction", subject="user")
    result = explain_unknown(manager.store, "u1", q, spec, (), records_at(manager.store, "u1", q), fact_budget=fact_budget, context_chars=chars)
    assert result["budget"]["combined_fact_count"] <= fact_budget
    assert result["budget"]["context_chars"] <= chars
    assert len(result["event_ids"]) < 2 and "evidence_budget_exhausted" in result["gaps"]


def test_unknown_does_not_read_future_pending_request(manager, request_factory, monkeypatch):
    first, second, q = add_context(manager, request_factory)
    future = request_factory("later", offset=2, object="IR", modality="current_fact", valid_from=None,
        source_text="后来方向是IR", analysis=SemanticAnalysis(uncertain=True))
    manager.ingest(future)
    original = manager.store.get_request
    def bounded(request_id):
        assert request_id != future.request_id
        return original(request_id)
    monkeypatch.setattr(manager.store, "get_request", bounded)
    from temporal_memory.evaluation.protocol import QuerySpec
    spec = QuerySpec(operation="scalar", predicate="primary_research_direction", subject="user")
    result = explain_unknown(manager.store, "u1", q, spec, (), records_at(manager.store, "u1", q), fact_budget=3, context_chars=8000)
    assert set(result["event_ids"]) == {first.episode.episode_id, second.episode.episode_id}


def test_unknown_empty_context_never_fabricates_sources(manager):
    q = make_query(())
    from temporal_memory.evaluation.protocol import QuerySpec
    spec = QuerySpec(operation="scalar", predicate="primary_research_direction", subject="user")
    result = explain_unknown(manager.store, "u1", q, spec, (), (), fact_budget=3, context_chars=8000)
    assert result["event_ids"] == [] and result["known_evidence"] == []
    assert "不生成引用" in result["message"]


def test_unknown_different_values_are_not_automatically_time_conflicts(manager, fact_factory, request_factory):
    from temporal_memory.evaluation.protocol import QuerySpec
    configured = request_factory("policy", modality="current_fact", source_text="NLP")
    manager.ingest(configured)
    q = make_query([VisibleEvent(event_id="e1", recorded_at=AT, text="evidence"),
                    VisibleEvent(event_id=configured.episode.episode_id, recorded_at=configured.episode.recorded_at, text="NLP")],
                   at=configured.processed_at, day=None)
    facts = [fact_factory(str(i), object=obj, modality="current_fact", recorded_at=AT, valid_from=None) for i, obj in enumerate(("NLP", "CV"))]
    records = tuple(EvidenceRecord(f, ("e1",), 1) for f in facts)
    spec = QuerySpec(operation="scalar", predicate="primary_research_direction", subject="user")
    result = explain_unknown(manager.store, "u1", q, spec, records, records, fact_budget=3, context_chars=8000)
    assert result["category"] == "unresolved_evidence"
    conditioned = tuple(EvidenceRecord(f.model_copy(update={"condition": "工作日", "valid_from": date(2026, 9, 1), "valid_to": date(2026, 9, 30)}), ("e1",), 1) for f in facts)
    result = explain_unknown(manager.store, "u1", q, spec, conditioned, conditioned, fact_budget=3, context_chars=8000)
    assert result["category"] == "conflicting_evidence"
    outside = q.model_copy(update={"valid_at": date(2026, 10, 1)})
    result = explain_unknown(manager.store, "u1", outside, spec, conditioned, conditioned, fact_budget=3, context_chars=8000)
    assert result["category"] == "insufficient_evidence"
    multivalue = tuple(EvidenceRecord(r.fact.model_copy(update={"predicate": "interest"}), r.event_ids, 1) for r in conditioned)
    spec = QuerySpec(operation="set", predicate="interest", subject="user")
    result = explain_unknown(manager.store, "u1", q, spec, multivalue, multivalue, fact_budget=3, context_chars=8000)
    assert result["category"] == "unresolved_evidence"


def test_errors_cannot_disguise_themselves_as_explained_unknown():
    with pytest.raises(ValueError):
        QueryReply(status="parse_error", explanation="unknown", uncertainty_reason="insufficient_evidence")
    with pytest.raises(ValueError):
        QueryReply(status="ok", answer_kind="SCALAR", value="NLP", explanation="unknown", uncertainty_reason="insufficient_evidence")


def test_http_length_uses_one_metered_request_and_keeps_usage():
    from temporal_memory.evaluation.telemetry import CachedChat, CallLedger
    from temporal_memory.providers.http import HTTPChatBackend, HTTPSettings
    class Transport:
        count = 0
        def post(self, path, payload):
            self.count += 1
            return {"model": "fixture", "choices": [{"finish_reason": "length", "message": {"content": "{partial"}}],
                    "usage": {"prompt_tokens": 70, "completion_tokens": 1024, "total_tokens": 1094}}
    transport, ledger = Transport(), CallLedger(max_calls=2)
    backend = HTTPChatBackend(HTTPSettings(base_url="https://fixture.invalid/v1", model_id="fixture"))
    backend._client = transport
    metered = CachedChat(backend, ledger)
    with pytest.raises(StructuredOutputError):
        LLMExtractor(StructuredGenerator(metered), {"work_city": "城市"}).extract(episode(memory()["evidence_text"]))
    assert transport.count == len(ledger.calls) == 1
    assert ledger.calls[0].completion_tokens == 1024 and ledger.calls[0].status == "parse_error"


def test_frozen_extractor_fallback_requires_identical_hash(tmp_path):
    from zipfile import ZipFile
    from temporal_memory.evaluation.repair_regression import _frozen_extractor
    source = "class LLMExtractor: pass\n"
    name = "src/temporal_memory/extraction/llm.py"
    config = tmp_path / "configuration.json"
    config.write_text(json.dumps({"code_sha256": {name: sha256(source.encode()).hexdigest()}}), encoding="utf-8")
    with ZipFile(tmp_path / "scoring_source_snapshot.zip", "w") as z:
        z.writestr(name, source)
    _, _, used = _frozen_extractor(tmp_path)
    assert used == "scoring_source_snapshot.zip"
    config.write_text(json.dumps({"code_sha256": {name: "wrong"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="matches"):
        _frozen_extractor(tmp_path)


def test_new_pilot_unknown_trace_passes_persisted_source_audit(tmp_path):
    import runpy
    from temporal_memory.evaluation.pilot import run_pilot
    run = tmp_path / "pilot"
    run_pilot(root=ROOT, archive=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip", source_lock=ROOT / "experiments/data/source_lock.json",
              pilot_path=ROOT / "configs/phase5.pilot.json", runtime_path=ROOT / "configs/phase5.runtime.json",
              fixture_path=ROOT / "experiments/annotations/dev_inputs_v1.json", output=run, mode="structured")
    score = runpy.run_path(str(ROOT / "scripts/score_phase5_run.py"))["score_run"]
    summary = score(run)
    assert summary["call_observations"]["actual_calls"] == 0
    trace = json.loads((run / "TM-S6-001/trace.json").read_bytes())
    q = next(q for q in trace["retrieval"]["Ours"] if q["query_id"] == "TM-S6-001-Q4")
    assert len(q["unknown_explanation"]["event_ids"]) == 2
    q["unknown_explanation"]["event_ids"].append("future")
    (run / "TM-S6-001/trace.json").write_text(json.dumps(trace, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="persisted"):
        score(run)
