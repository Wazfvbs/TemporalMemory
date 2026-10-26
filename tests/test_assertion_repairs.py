import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from temporal_memory.contracts import Episode, PolicyConfig, RelationAssessment, SemanticAnalysis, UpdateAction
from temporal_memory.contracts.assertions import AssertionRecord, CompatibilityAssessment
from temporal_memory.extraction.assertions import AssertionExtractor, CompatibilityAnalyzer, ScopedMemory
from temporal_memory.extraction.durable import DurableMemoryPipeline
from temporal_memory.extraction.llm import make_candidate
from temporal_memory.extraction.pipeline import PipelineError
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.memory.compatibility import CompatibilityMemoryManager, CompatibilityPolicy
from temporal_memory.memory.policy import ConservativePolicy
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage import SQLiteStore
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory


POLICY = PolicyConfig(single_valued_predicates=frozenset({"primary_residence", "primary_office_city"}),
                      multi_valued_predicates=frozenset({"interest"}), version="assertion-compatible-v2")


def memory(source="我喜欢茶", **changes):
    return dict(subject="user", predicate="interest", object="茶", modality="preference", condition=None,
                evidence_text=source, start_expression=None, end_expression=None, uncertain=False,
                polarity="affirmed", condition_scope="unconditional", uncertainty_dimensions=[],
                current_observation=False, observation_evidence=None, transition=None) | changes


def extraction(*items):
    return json.dumps({"memories": items}, ensure_ascii=False)


def analysis(**changes):
    return json.dumps(dict(intent="assert", retain=True, uncertain=False, target_fact_id=None,
                           evidence_text=None, relations=[], compatibility=[]) | changes, ensure_ascii=False)


def pipeline(store, replies, *, max_attempts=2):
    backend = MockChatBackend(replies)
    generator = StructuredGenerator(backend, max_attempts=max_attempts, detailed_feedback=True)
    service = DurableMemoryPipeline(CompatibilityMemoryManager(store, POLICY),
        AssertionExtractor(generator, {"interest": "兴趣", "primary_residence": "主要居住城市", "primary_office_city": "主要办公城市"}),
        CompatibilityAnalyzer(generator, POLICY))
    return service, backend


def timestamp(month, day=1):
    return datetime(2026, month, day, 10, tzinfo=timezone(timedelta(hours=8)))


def episode(identifier, source, at):
    return Episode(episode_id=identifier, user_id="u", source_type="fixture", source_text=source,
                   recorded_at=at, created_at=at)


@pytest.mark.parametrize("reply,status", [
    ("bad-json", "invalid_json"),
    (extraction(memory(object="咖啡")), "ungrounded_memory"),
    (extraction(memory(subject="invented")), "unconfigured_subject_or_predicate"),
    (ModelCallError("transport_error", retryable=True, category="TimeoutError"), "transport_error"),
])
def test_source_and_failed_reply_survive_without_accepting_invalid_fact(reply, status):
    with AssertionStore() as store:
        service, backend = pipeline(store, [reply, reply])
        source = episode("failed", "我喜欢茶", timestamp(3))
        with pytest.raises(PipelineError):
            service.process(source, processed_at=source.created_at)
        assert store.get_episode("failed") == source
        assert store.list_latest("u") == store.assertions("u") == ()
        attempts = store.attempts("u")
        assert len(attempts) == len(backend.calls) == 2
        assert all(a.trace.status == status for a in attempts)
        assert attempts[0].response_text == (reply if isinstance(reply, str) else None)
        if status == "ungrounded_memory":
            assert attempts[0].diagnostics["observed_value"] == "咖啡"
        if status == "unconfigured_subject_or_predicate":
            assert attempts[0].diagnostics["observed_subject"] == "invented"
            assert attempts[0].diagnostics["allowed_subjects"] == ["user"]
            assert "invented" in backend.calls[1][-1]["content"]
        if status == "transport_error":
            assert attempts[0].diagnostics["transport_category"] == "TimeoutError"
        assert store.processing_events("u")[-1].phase == "failed"


def test_empty_extraction_preserves_episode_and_processing_status():
    with AssertionStore() as store:
        service, _ = pipeline(store, [extraction()])
        source = episode("empty", "说不清楚的原始陈述", timestamp(3))
        assert service.process(source, processed_at=source.created_at) == ()
        assert store.get_episode("empty") == source
        assert [e.phase for e in store.processing_events("u")] == ["received", "extracted", "prepared", "applied"]


def test_valid_assertions_survive_later_analysis_failure():
    with AssertionStore() as store:
        service, _ = pipeline(store, [extraction(memory()), "bad", "bad"])
        source = episode("analysis-fail", "我喜欢茶", timestamp(3))
        with pytest.raises(PipelineError):
            service.process(source, processed_at=source.created_at)
        assert len(store.assertions("u")) == 1
        assert store.list_latest("u") == ()


def test_source_and_assertions_survive_atomic_fact_batch_failure(monkeypatch):
    with AssertionStore() as store:
        service, backend = pipeline(store, [extraction(memory(), memory(predicate="primary_residence", object="上海",
            modality="current_fact", evidence_text="我现在住上海")), analysis(), analysis()])
        source = episode("batch", "我喜欢茶，我现在住上海", timestamp(3))
        original = store.add_source
        calls = 0

        def fail_second(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("injected batch failure")
            original(*args)

        monkeypatch.setattr(store, "add_source", fail_second)
        generate = backend.generate

        def outside_transaction(*args):
            assert not store._connection.in_transaction
            return generate(*args)

        backend.generate = outside_transaction
        with pytest.raises(RuntimeError, match="batch failure"):
            service.process(source, processed_at=source.created_at)
        assert len(store.assertions("u")) == 2
        assert store.get_episode("batch") == source
        assert store.list_latest("u") == store.list_outcomes("u") == ()


@pytest.mark.parametrize("modality,extra", [
    ("hypothesis", {"uncertain": True, "uncertainty_dimensions": ["modality"]}),
    ("current_fact", {"polarity": "negated"}),
    ("current_fact", {"polarity": "unknown"}),
])
def test_uncertain_or_negative_claims_are_retained_but_never_positive_facts(modality, extra):
    with AssertionStore() as store:
        source = episode("guard", "我可能不喜欢茶", timestamp(3))
        service, _ = pipeline(store, [extraction(memory(source.source_text, modality=modality, **extra)), analysis()])
        result = service.process(source, processed_at=source.created_at)
        assert result[0].event.action == UpdateAction.CONFIRM
        assert len(store.assertions("u")) == 1
        assert store.list_latest("u") == ()


def test_truncation_does_not_retry_same_cap_and_partial_reply_is_saved():
    with AssertionStore() as store:
        service, backend = pipeline(store, [ModelCallError("incomplete_completion", retryable=True,
            response_content='{"memories":[', finish_reason="length", prompt_tokens=100, completion_tokens=1024)])
        source = episode("truncated", "我喜欢茶", timestamp(3))
        with pytest.raises(PipelineError):
            service.process(source, processed_at=source.created_at)
        assert len(backend.calls) == 1
        assert store.attempts("u")[0].response_text == '{"memories":['
        assert store.attempts("u")[0].diagnostics["finish_reason"] == "length"
        assert store.attempts("u")[0].trace.completion_tokens == 1024


def test_source_id_and_successful_replay_are_idempotent():
    with AssertionStore() as store:
        service, backend = pipeline(store, [extraction(memory()), analysis()])
        source = episode("repeat", "我喜欢茶", timestamp(3))
        result = service.process(source, processed_at=source.created_at)
        assert service.process(source, processed_at=timestamp(4)) == result
        assert len(backend.calls) == 2
        changed = Episode.model_validate(source.model_dump() | {"source_text": "别的陈述"})
        with pytest.raises(ValueError, match="different content"):
            service.process(changed, processed_at=timestamp(4))
        assert len(store.assertions("u")) == 1


@pytest.mark.parametrize("changes,expected", [
    ({}, "COEXIST"),
    ({"can_coexist": None}, "CONFIRM"),
    ({"same_assertion": True}, "CONFIRM"),
    ({"relation": "contradictory"}, "CONFIRM"),
    ({"relation": "equivalent"}, "CONFIRM"),
    ({"uncertain": True}, "CONFIRM"),
    ({"intent": "correct"}, "CONFIRM"),
    ({"predicate": "primary_residence"}, "CONFIRM"),
    ({"modality": "future_plan"}, "CONFIRM"),
    ({"evidence": "我也喜欢咖啡"}, "CONFIRM"),
    ({"old_condition": "工作时"}, "CONFIRM"),
])
def test_independent_compatibility_is_required_and_does_not_bypass_guards(request_factory, changes, expected):
    source = "我也喜欢咖啡，原先喜欢的茶依然喜欢。"
    predicate = changes.get("predicate", "interest")
    modality = changes.get("modality", "preference")
    old = request_factory("old", predicate=predicate, modality=modality, object="茶", valid_from=None,
                          condition=changes.get("old_condition")).candidate
    assessment = CompatibilityAssessment(fact_id=old.fact_id, same_assertion=changes.get("same_assertion", False),
        can_coexist=changes.get("can_coexist", True), evidence_text=changes.get("evidence", source))
    sem = SemanticAnalysis(intent=changes.get("intent", "assert"), uncertain=changes.get("uncertain", False),
        relations=(RelationAssessment(fact_id=old.fact_id, relation=changes.get("relation", "complementary")),),
        compatibility=(assessment,))
    request = request_factory("new", offset=1, predicate=predicate, modality=modality, object="咖啡", valid_from=None,
                              source_text=source, analysis=sem)
    assert ConservativePolicy(POLICY).decide(request, (old,)).action == UpdateAction.CONFIRM
    assert CompatibilityPolicy(POLICY).decide(request, (old,)).action.value == expected


def test_same_assertion_exact_duplicate_still_merges(request_factory):
    old = request_factory("old", predicate="interest", object="茶", modality="preference", valid_from=None).candidate
    request = request_factory("new", offset=1, predicate="interest", object="茶", modality="preference", valid_from=None)
    assert CompatibilityPolicy(POLICY).decide(request, (old,)).action == UpdateAction.MERGE


def test_new_relation_contract_keeps_raw_complementary_and_accepts_independent_claim():
    with AssertionStore() as store:
        first = episode("first", "我喜欢茶", timestamp(3))
        service, _ = pipeline(store, [extraction(memory()), analysis()])
        old = service.process(first, processed_at=first.created_at)[0].accepted_fact_id
        second = episode("second", "我也喜欢咖啡，原先喜欢的茶依然喜欢。", timestamp(4))
        service, _ = pipeline(store, [extraction(memory(second.source_text, object="咖啡")),
            analysis(relations=[{"fact_id": old, "relation": "complementary"}], compatibility=[
                {"fact_id": old, "same_assertion": False, "can_coexist": True, "evidence_text": second.source_text}])])
        result = service.process(second, processed_at=second.created_at)
        assert result[0].event.action == UpdateAction.COEXIST
        assert {f.object for f in store.list_latest("u")} == {"茶", "咖啡"}
        assert store.get_request(result[0].event.update_id).analysis.relations[0].relation == "complementary"


@pytest.mark.parametrize("source,modality,condition,rejected", [
    ("从2026-01-01起直到现在，我唯一的主要办公城市是北京。", "current_plan", None, True),
    ("从2026-01-01起直到现在，我唯一的主要办公城市是北京。", "current_fact", None, False),
    ("我计划明年把主要办公城市改为北京。", "future_plan", None, False),
    ("如果获批，我计划明年把主要办公城市改为北京。", "future_plan", "如果获批", False),
    ("我希望现在的主要办公城市是北京。", "current_plan", None, False),
])
def test_realized_state_and_positive_conditional_plans_have_separate_modality_guards(source, modality, condition, rejected):
    with AssertionStore() as store:
        raw = memory(source, predicate="primary_office_city", object="北京", modality=modality, condition=condition,
                     condition_scope="conditional" if condition else "unconditional")
        service, backend = pipeline(store, [extraction(raw), analysis()], max_attempts=1)
        origin = episode("modality", source, timestamp(6))
        if rejected:
            with pytest.raises(PipelineError):
                service.process(origin, processed_at=origin.created_at)
            assert store.attempts("u")[0].trace.status == "plan_without_intent_evidence"
            assert not store.assertions("u")
        else:
            service.process(origin, processed_at=origin.created_at)
            assert store.assertions("u")[0].memory.modality == modality


def test_positive_legacy_relation_cannot_override_negative_compatibility(request_factory):
    old = request_factory("old", predicate="interest", object="茶", modality="preference", valid_from=None).candidate
    sem = SemanticAnalysis(relations=(RelationAssessment(fact_id=old.fact_id, relation="different"),),
        compatibility=(CompatibilityAssessment(fact_id=old.fact_id, same_assertion=False, can_coexist=False, evidence_text=None),))
    request = request_factory("new", offset=1, predicate="interest", object="咖啡", modality="preference", valid_from=None, analysis=sem)
    assert ConservativePolicy(POLICY).decide(request, (old,)).action == UpdateAction.COEXIST
    assert CompatibilityPolicy(POLICY).decide(request, (old,)).action == UpdateAction.CONFIRM


def test_invalid_compatibility_quote_becomes_uncertain_instead_of_failing_candidate():
    source = episode("compat-quote", "我喜欢咖啡，也喜欢茶", timestamp(3))
    item = ScopedMemory.model_validate_json(json.dumps(memory(source.source_text, object="咖啡"), ensure_ascii=False))
    candidate = make_candidate(source, item, 0).fact
    old = candidate.model_copy(update={"fact_id": "old-fact", "object": "茶"})
    reply = analysis(
        relations=[{"fact_id": "old-fact", "relation": "different"}],
        compatibility=[{"fact_id": "old-fact", "same_assertion": False,
                        "can_coexist": True, "evidence_text": "模型编造的证据"}],
    )
    analyzer = CompatibilityAnalyzer(StructuredGenerator(MockChatBackend([reply]), max_attempts=1), POLICY)
    result, _ = analyzer.analyze(source, candidate, (old,))
    assert result.uncertain is True
    assert result.compatibility[0].can_coexist is None
    assert result.compatibility[0].evidence_text is None


def add_claim(store, source, raw, *, known_at=None):
    from temporal_memory.extraction.assertions import ScopedMemory
    item = ScopedMemory.model_validate_json(json.dumps(raw, ensure_ascii=False))
    generator = StructuredGenerator(MockChatBackend([]))
    extractor = AssertionExtractor(generator, {"primary_residence": "居住城市"})
    from temporal_memory.extraction.assertions import AssertionExtractionOutput
    extractor.validate_output(source, AssertionExtractionOutput(memories=(item,)))
    candidate = make_candidate(source, item, 0)
    record = AssertionRecord(assertion_id="a_" + source.episode_id, episode_id=source.episode_id,
        user_id=source.user_id, known_at=known_at or source.created_at, memory=candidate.fact, evidence=candidate.evidence,
        content_status="explicit", polarity=item.polarity, condition_scope=item.condition_scope,
        uncertainty_dimensions=item.uncertainty_dimensions, current_observation=item.current_observation,
        observation_evidence=item.observation_evidence, transition=item.transition)
    with store.transaction():
        store.add_episode(source)
        store.add_assertion(record)
    return record


def history_fixture(store, *, transition=True, scope="2月", unique="只搬过这一次", late=None):
    old_text = "从2026年2月起到今天，我唯一的主要居住城市一直是北京。"
    add_claim(store, episode("early", old_text, timestamp(3)), memory(old_text, predicate="primary_residence", object="北京",
        modality="current_fact", start_expression="2026年2月", end_expression="今天", current_observation=True,
        observation_evidence=old_text, uncertainty_dimensions=["time"]))
    now_text = "我现在唯一的主要居住城市是上海。"
    add_claim(store, episode("now", now_text, timestamp(6)), memory(now_text, predicate="primary_residence", object="上海",
        modality="current_fact", current_observation=True, observation_evidence=now_text, uncertainty_dimensions=["time"]))
    if transition:
        text = f"补充历史：我在2026-05-13从北京搬到上海，从{scope}到现在这段时间里{unique}。"
        add_claim(store, episode("late", text, timestamp(7)), memory(text, predicate="primary_residence", object="上海",
            modality="historical_fact", start_expression="2026-05-13", uncertainty_dimensions=["time"],
            transition={"previous_object": "北京", "new_object": "上海", "change_expression": "2026-05-13", "evidence_text": text,
                        "single_change_evidence": unique if unique else None,
                        "scope_start_expression": scope, "scope_end_expression": "现在"}), known_at=late)
    return AssertionHistory(store, single_valued_predicates={"primary_residence"})


def test_current_self_report_and_historical_unknown_remain_separate():
    with AssertionStore() as store:
        history = history_fixture(store, transition=False)
        current = history.latest_observation("u", "user", "primary_residence", known_at=timestamp(6))
        past = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6))
        assert current.value == "上海" and current.role == "latest_self_report"
        assert past.status == "unknown" and past.value is None
        assert set(past.evidence_episode_ids) == {"early", "now"}
        assert past.gaps and not past.derivations


def test_time_only_uncertainty_does_not_discard_clear_current_content_or_rewrite_model_flag():
    with AssertionStore() as store:
        text = "我现在住上海，记不清从什么时候开始。"
        raw = memory(text, predicate="primary_residence", object="上海", modality="current_fact", uncertain=True,
                     uncertainty_dimensions=["time"], current_observation=True, observation_evidence=text)
        service, _ = pipeline(store, [extraction(raw), analysis()])
        service.process(episode("time-only", text, timestamp(6)), processed_at=timestamp(6))
        record = store.assertions("u")[0]
        assert record.content_status == "explicit" and record.model_uncertain is True
        assert record.memory.valid_from is None
        assert json.loads(store.attempts("u")[0].response_text)["memories"][0]["uncertain"] is True
        history = AssertionHistory(store, single_valued_predicates={"primary_residence"})
        assert history.latest_observation("u", "user", "primary_residence", known_at=timestamp(6)).value == "上海"
        assert history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6)).status == "unknown"


def test_bounded_single_transition_proofs_respect_known_time_and_never_extend_unknown_end():
    with AssertionStore() as store:
        history = history_fixture(store)
        before = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6))
        after = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(7))
        earlier = history.at("u", "user", "primary_residence", date(2026, 4, 10), known_at=timestamp(8))
        assert before.status == "unknown" and "late" not in before.evidence_episode_ids
        assert after.value == "上海" and earlier.value == "北京"
        assert after.derivations[0].valid_from == date(2026, 5, 13)
        assert after.derivations[0].valid_to == date(2026, 7, 1)
        assert earlier.derivations[0].valid_from == date(2026, 3, 1)
        assert history.at("u", "user", "primary_residence", date(2026, 2, 1), known_at=timestamp(8)).status == "unknown"
        assert history.at("u", "user", "primary_residence", date(2026, 7, 2), known_at=timestamp(8)).status == "unknown"
        proofs = history.materialize("u", "user", "primary_residence", known_at=timestamp(7))
        assert len(proofs) == 2
        assert store.list_latest("u") == ()
        assert len(store.derivations("u", known_at=timestamp(8))) == 2
        assert store.derivations("u", known_at=timestamp(6)) == ()
        tampered = type(proofs[0]).model_validate(proofs[0].model_dump() | {"object": "伪造城市"})
        with pytest.raises(ValueError, match="source proof"), store.transaction():
            store.add_derivation(tampered, single_valued_predicates={"primary_residence"})


@pytest.mark.parametrize("scope,unique", [("二月", "只搬过这一次"), ("2月", ""), ("2月", "只有这一次旅行")])
def test_missing_scope_or_unique_state_change_does_not_derive(scope, unique):
    with AssertionStore() as store:
        history = history_fixture(store, scope=scope, unique=unique)
        assert history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(7)).status == "unknown"


def test_future_assertion_is_not_even_read_by_history_query(monkeypatch):
    with AssertionStore() as store:
        history = history_fixture(store, late=timestamp(8))
        original = store.assertions

        def filtered(user_id, *, known_at):
            result = original(user_id, known_at=known_at)
            assert all(a.known_at <= known_at for a in result)
            assert all(a.episode_id != "late" for a in result)
            return result

        monkeypatch.setattr(store, "assertions", filtered)
        answer = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(7))
        assert answer.status == "unknown" and "late" not in answer.evidence_episode_ids


def test_later_conflicting_observation_blocks_proof_without_rewriting_saved_proof():
    with AssertionStore() as store:
        history = history_fixture(store)
        history.materialize("u", "user", "primary_residence", known_at=timestamp(7))
        text = "我现在的主要居住城市是广州。"
        add_claim(store, episode("conflict", text, timestamp(4)), memory(text, predicate="primary_residence", object="广州",
            modality="current_fact", current_observation=True, observation_evidence=text), known_at=timestamp(8))
        assert history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(7)).value == "上海"
        assert history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(8)).status == "conflicting"
        assert history.at("u", "user", "primary_residence", date(2026, 2, 1), known_at=timestamp(8)).status == "unknown"
        assert len(store.derivations("u", known_at=timestamp(8))) == 2


def test_evidence_budget_counts_intermediate_anchor_and_constraint():
    with AssertionStore() as store:
        history_fixture(store)
        history = AssertionHistory(store, single_valued_predicates={"primary_residence"}, evidence_budget=1)
        answer = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(7))
        assert answer.status == "unknown" and answer.gaps == ("evidence_budget_exceeded",)
        assert answer.evidence_episode_ids == ()


def test_empty_evidence_is_not_fabricated_and_invalid_query_is_not_unknown():
    with AssertionStore() as store:
        history = AssertionHistory(store, single_valued_predicates={"primary_residence"})
        answer = history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6))
        assert answer.status == "unknown" and answer.evidence_episode_ids == ()
        with pytest.raises(ValueError, match="query"):
            history.at("u", "user", "typo_predicate", date(2026, 5, 22), known_at=timestamp(6))
        with pytest.raises(ValueError, match="query"):
            history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=datetime(2026, 6, 1))
        with pytest.raises(ValueError, match="conditions"):
            history.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6), satisfied_conditions="如果获批")


def test_source_scope_and_derived_evidence_cannot_be_forged():
    with AssertionStore() as store:
        history_fixture(store)
        record = store.assertions("u")[-1]
        with pytest.raises(sqlite3.IntegrityError, match="append-only"), store.transaction():
            store._connection.execute("UPDATE assertions SET known_at = ?", ("1900-01-01",))
        from temporal_memory.contracts.assertions import TransitionMention
        forged = TransitionMention.model_validate(record.transition.model_dump() | {"scope_start_expression": "2026-01-01"})
        tampered = AssertionRecord.model_validate(record.model_dump() | {"assertion_id": "forged", "transition": forged})
        with pytest.raises(ValueError, match="grounding"), store.transaction():
            store.add_assertion(tampered)


@pytest.mark.parametrize("scope,condition,modality", [
    ("unknown", None, "current_fact"), ("conditional", "如果获批", "current_fact"),
    ("unconditional", None, "future_plan"), ("unconditional", None, "hypothesis"),
])
def test_unknown_conditions_and_nonfacts_are_not_current_observations(scope, condition, modality):
    with AssertionStore() as store:
        text = "如果获批，我现在计划去上海。"
        add_claim(store, episode("scope", text, timestamp(6)), memory(text, predicate="primary_residence", object="上海",
            modality=modality, condition_scope=scope, condition=condition, current_observation=True, observation_evidence=text))
        history = AssertionHistory(store, single_valued_predicates={"primary_residence"})
        assert history.latest_observation("u", "user", "primary_residence", known_at=timestamp(7)).status == "unknown"


def test_explicit_additive_migration_preserves_legacy_facts_sources_and_versions(tmp_path, request_factory):
    from temporal_memory.memory import MemoryManager
    from temporal_memory.graph.projection import GraphProjector
    path = tmp_path / "legacy.sqlite"
    request = request_factory()
    with SQLiteStore(path) as store:
        MemoryManager(store).ingest(request)
        rows = {table: tuple(tuple(r) for r in store._connection.execute(f"SELECT * FROM {table}"))
                for table in ("episodes", "facts", "updates", "fact_revisions", "fact_sources")}
        graph_before = GraphProjector(store).refresh("u1")
    with AssertionStore(path, read_only=True) as store:
        assert not store.assertion_schema
        assert store.assertions("u1") == ()
    with AssertionStore(path) as store:
        assert store.assertion_schema
        for table, before in rows.items():
            assert tuple(tuple(r) for r in store._connection.execute(f"SELECT * FROM {table}")) == before
        assert GraphProjector(store).refresh("u1") == graph_before
        with pytest.raises(sqlite3.IntegrityError, match="immutable"), store.transaction():
            store._connection.execute("DELETE FROM episodes")
    with SQLiteStore(path) as store:
        assert store._connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert len(store.list_latest("u1")) == 1
