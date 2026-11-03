import json
from datetime import date, timedelta

import pytest

from temporal_memory.contracts import PolicyConfig, SemanticAnalysis, RelationAssessment, UpdateAction
from temporal_memory.contracts.layered import LayeredAssertionRecord, parse_assertion
from temporal_memory.extraction.assertions import AssertionExtractor, CompatibilityAnalyzer
from temporal_memory.extraction.layered import LayeredExtractor, LayeredMemoryPipeline, entity_registry, resolve_name
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError, OutputRejected
from temporal_memory.memory.compatibility import CompatibilityPolicy
from temporal_memory.memory.retention import RetentionAnalyzer, RetentionMemoryManager, RetentionPolicy
from temporal_memory.providers.mock import MockChatBackend, MockEmbeddingBackend
from temporal_memory.providers.config import load_settings, build_pipeline
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory
from test_assertion_repairs import memory, extraction, analysis, episode, timestamp, POLICY


def extractor(replies, **kwargs):
    backend = MockChatBackend(replies)
    generator = StructuredGenerator(backend, max_attempts=1)
    return LayeredExtractor(generator, {"interest": "兴趣", "primary_residence": "主要居住地",
        "primary_office_city": "主要办公城市", "uses_language": "项目语言", "participates_in": "参与项目"},
        entity_object_predicates=("participates_in",), **kwargs), backend


def service(store, replies):
    ext, backend = extractor(replies)
    return LayeredMemoryPipeline(RetentionMemoryManager(store, POLICY), ext,
        RetentionAnalyzer(ext.generator, POLICY)), backend


def retained(**changes):
    return json.dumps(json.loads(analysis(**changes)) | {"retention_reason": "durable_assertion"}, ensure_ascii=False)


def transition(**changes):
    text = "我在2026-05-13从北京搬到上海"
    return dict(previous_object="北京", new_object="上海", change_expression="从北京搬到上海",
        evidence_text=text, single_change_evidence="从2月到现在这段时间里只搬过这一次",
        scope_start_expression="2026-05-13", scope_end_expression=None) | changes


def movement(**changes):
    text = "补充一段历史：我在2026-05-13从北京搬到上海，从2月到现在这段时间里只搬过这一次。"
    return memory(text, predicate="primary_residence", object="上海", modality="historical_fact",
                  start_expression="2026-05-13", transition=transition()) | changes


def test_open_relation_mode_accepts_new_grounded_relation_without_relaxing_source_checks():
    reply = extraction(memory(predicate="owns", object="设备", evidence_text="我拥有设备", entity_type="device"))
    backend = MockChatBackend([reply])
    ext = LayeredExtractor(StructuredGenerator(backend, max_attempts=1),
        {"likes": "偏好"}, open_relations=True)
    result = ext.extract(episode("open-relation", "我拥有设备", timestamp(3)))
    assert result.candidates[0].fact.predicate == "owns"
    assert result.candidates[0].raw.entity_type == "device"

    invalid = extraction(memory(predicate="owns", object="不存在", evidence_text="我拥有设备"))
    with pytest.raises(StructuredOutputError):
        LayeredExtractor(StructuredGenerator(MockChatBackend([invalid]), max_attempts=1),
            {"likes": "偏好"}, open_relations=True).extract(episode("open-invalid", "我拥有设备", timestamp(3)))


def test_new_entity_object_is_retained_when_relation_introduces_it():
    text = "我今天参加了讲座"
    reply = extraction(memory(predicate="participates_in", object="讲座", evidence_text=text,
                              modality="current_fact", start_expression="今天"))
    ext = LayeredExtractor(StructuredGenerator(MockChatBackend([reply]), max_attempts=1),
        {"participates_in": "参与对象"}, entity_object_predicates=("participates_in",),
        open_relations=True)
    result = ext.extract(episode("new-object", text, timestamp(3)))
    assert result.candidates[0].fact.object == "讲座"
    assert "new_entity_object" in result.candidates[0].issues


def test_source_whitespace_variation_is_resolved_without_rewriting_model_output():
    source = "我参与的项目“星河-01”使用Go开发。"
    predicted = "我参与的项目“星河 -01”使用 Go 开发。"
    reply = extraction(
        memory(predicted, subject="entity_297f713578bf528f", predicate="uses_language",
               object="Go", evidence_text=predicted),
        memory(predicted, predicate="participates_in", object="星河 -01", evidence_text=predicted),
    )
    ext = LayeredExtractor(StructuredGenerator(MockChatBackend([reply]), max_attempts=1),
        {"uses_language": "项目语言", "participates_in": "参与项目"},
        entity_object_predicates=("participates_in",), open_relations=True)
    result = ext.extract(episode("source-whitespace", source, timestamp(3)))
    assert len(result.candidates) == 2
    assert all(item.evidence.evidence_text == source for item in result.candidates)
    assert all(item.original["evidence_text"] == predicted for item in result.candidates)
    assert all(any(r.rule == "source-whitespace-v1" for r in item.resolutions)
               for item in result.candidates)


def test_new_unquoted_object_whitespace_uses_exact_source_and_keeps_prediction():
    source = "我现在正在参与星河-02项目"
    predicted = "我现在正在参与星河 -02 项目"
    ext, backend = extractor([extraction(memory(predicted, predicate="participates_in",
        object="星河 -02 项目", evidence_text=predicted, modality="current_fact"))])
    candidate, = ext.extract(episode("new-spaced-object", source, timestamp(3))).candidates
    assert candidate.fact.object == "星河-02项目"
    assert candidate.evidence.evidence_text == source
    assert candidate.original["object"] == "星河 -02 项目"
    assert any(r.field == "object" and r.rule == "source-whitespace-v1" for r in candidate.resolutions)
    assert len(backend.calls) == 1


@pytest.mark.parametrize("value", ["星河-03项目", "星河02项目", "银河-02项目"])
def test_new_object_formatting_does_not_repair_identity_changes(value):
    source = "我现在正在参与星河-02项目"
    ext, _ = extractor([extraction(memory(source, predicate="participates_in",
        object=value, evidence_text=source, modality="current_fact"))])
    with pytest.raises(StructuredOutputError):
        ext.extract(episode("wrong-new-object", source, timestamp(3)))


@pytest.mark.parametrize("aux", ["invalid", {"wrong_key": "value"}, [], 7, True])
def test_invalid_auxiliary_never_drops_grounded_assertion_and_raw_reply_is_immutable(aux):
    raw = memory(transition=aux)
    reply = extraction(raw)
    with AssertionStore() as store:
        pipe, backend = service(store, [reply, retained()])
        source = episode("aux", "我喜欢茶", timestamp(3))
        result = pipe.process(source, processed_at=source.created_at)
        assert result[0].event.action == UpdateAction.ADD
        record, = store.assertions("u")
        assert record.transition is None
        assert record.validation_issues == ("transition_rejected",)
        assert record.raw_memory == raw
        assert store.attempts("u")[0].response_text == reply
        assert len(backend.calls) == 2  # no second extraction for an auxiliary failure
        assert parse_assertion(record.model_dump_json()) == record


@pytest.mark.parametrize("changes", [
    {"object": "咖啡"}, {"evidence_text": "我喜欢咖啡"}, {"subject": "invented"},
    {"start_expression": "2026-01-01"}, {"predicate": "invented"}, {"uncertain": "false"},
])
def test_invalid_core_still_rejected(changes):
    ext, _ = extractor([extraction(memory(**changes))])
    with pytest.raises(StructuredOutputError):
        ext.extract(episode("core", "我喜欢茶", timestamp(3)))


def test_unique_entity_format_resolution_requires_literal_source_and_keeps_prediction():
    text = "我参与的项目“北斗-07”使用Go开发。"
    raw = memory(text.replace("北斗-07", "北斗 -07"), subject="北斗 -07", predicate="uses_language",
                 object="Go", modality="current_fact")
    ext, backend = extractor([extraction(raw)])
    candidate, = ext.extract(episode("entity", text, timestamp(3))).candidates
    assert candidate.fact.subject == "北斗-07"
    assert candidate.original["subject"] == "北斗 -07"
    assert candidate.evidence.evidence_text == text
    assert len(candidate.resolutions) == 2
    system = backend.calls[0][0]["content"]
    assert '"enum"' in system and "entity_" in system
    assert "extraction" not in candidate.original


def test_entity_ids_resolve_without_rewriting_quote():
    text = "我参与的项目“北斗-07”使用Go开发。"
    registry = entity_registry(text, ("user",))
    identifier = next(k for k, v in registry.items() if v == "北斗-07")
    ext, _ = extractor([extraction(memory(text, subject=identifier, predicate="uses_language", object="Go"))])
    item, = ext.extract(episode("ids", text, timestamp(3))).candidates
    assert item.fact.subject == "北斗-07"
    assert item.resolutions[0].rule == "entity-id-v1"


def test_ambiguous_entity_is_rejected_but_source_whitespace_is_repaired():
    with pytest.raises(OutputRejected, match="ambiguous"):
        resolve_name("北 斗-07", {"a": "北斗-07", "b": "北斗 -07"}, "subject", [])
    text = "我参与的项目“北斗-07”使用Go开发。"
    raw = memory(text.replace("北斗-07", "北斗 -07").replace("Go", " Go "),
                 subject="北斗 -07", predicate="uses_language", object="Go")
    ext, _ = extractor([extraction(raw)])
    candidate, = ext.extract(episode("space", text, timestamp(3))).candidates
    assert candidate.evidence.evidence_text == text
    assert any(item.rule == "source-whitespace-v1" for item in candidate.resolutions)


def test_pronoun_without_literal_entity_evidence_is_not_silently_grounded():
    text = "“北斗-07”办公室在上海，我正在参与该项目。"
    ext, _ = extractor([extraction(memory("我正在参与该项目", predicate="participates_in", object="北斗 -07"))])
    with pytest.raises(StructuredOutputError):
        ext.extract(episode("pronoun", text, timestamp(3)))


@pytest.mark.parametrize("modality,extra", [
    ("future_plan", {"condition": "如果获批", "condition_scope": "conditional"}),
    ("hypothesis", {"uncertain": True, "uncertainty_dimensions": ["modality"]}),
    ("current_fact", {"polarity": "negated"}),
    ("current_fact", {"condition_scope": "unknown"}),
])
def test_observation_does_not_promote_plan_hypothesis_negation_or_unknown_conditions(modality, extra):
    text = "我现在可能住上海，如果获批我计划搬家。"
    ext, _ = extractor([extraction(memory(text, predicate="primary_residence", object="上海", modality=modality,
        current_observation=True, observation_evidence=text, **extra))])
    item, = ext.extract(episode("obs-guard", text, timestamp(3))).candidates
    assert item.raw.current_observation is False
    assert item.raw.modality == modality


def test_present_observation_is_independent_of_historical_modality_and_unknown_start():
    text = "从2026年2月起到今天，我唯一的主要居住城市一直是北京。"
    ext, _ = extractor([extraction(memory(text, predicate="primary_residence", object="北京", modality="historical_fact",
        start_expression="2026年2月", end_expression="今天"))])
    item, = ext.extract(episode("anchor", text, timestamp(3))).candidates
    assert item.raw.modality == item.original["modality"] == "historical_fact"
    assert item.fact.valid_from is None
    assert item.raw.current_observation is True
    assert item.observation_origin == "source-rule-v1"


@pytest.mark.parametrize("known,day,status,value", [
    (timestamp(6), date(2026, 5, 22), "unknown", None),
    (timestamp(7), date(2026, 5, 22), "supported", "上海"),
    (timestamp(7), date(2026, 4, 10), "supported", "北京"),
    (timestamp(7), date(2026, 2, 15), "unknown", None),
    (timestamp(8), date(2026, 7, 2), "unknown", None),
])
def test_bounded_history_separates_event_constraint_observation_and_knowledge_times(known, day, status, value):
    first = "从2026年2月起到今天，我唯一的主要居住城市一直是北京。"
    with AssertionStore() as store:
        pipe, _ = service(store, [extraction(memory(first, predicate="primary_residence", object="北京",
            modality="historical_fact", start_expression="2026年2月", end_expression="今天")), retained()])
        source = episode("anchor", first, timestamp(3))
        pipe.process(source, processed_at=source.created_at)
        old, = store.list_latest("u")
        relation = retained(relations=[{"fact_id": old.fact_id, "relation": "contradictory"}],
            compatibility=[{"fact_id": old.fact_id, "same_assertion": False, "can_coexist": False,
                            "evidence_text": movement()["evidence_text"]}])
        pipe, _ = service(store, [extraction(movement()), relation])
        source = episode("move", movement()["evidence_text"], timestamp(7))
        pipe.process(source, processed_at=source.created_at)
        history = AssertionHistory(store, single_valued_predicates={"primary_residence"})
        result = history.at("u", "user", "primary_residence", day, known_at=known)
        assert (result.status, result.value) == (status, value)
        if known == timestamp(6):
            assert "move" not in result.evidence_episode_ids
        proofs = history.materialize("u", "user", "primary_residence", known_at=timestamp(7))
        assert len(proofs) == 2
        assert min(p.valid_from for p in proofs) == date(2026, 3, 1)
        assert max(p.valid_to for p in proofs) == date(2026, 7, 1)
        assert store.derivations("u", known_at=timestamp(6)) == ()


def test_unique_city_does_not_imply_unique_transition():
    text = "从2026-05-10开始，我的唯一主要办公城市由北京变为上海。"
    raw = memory(text, predicate="primary_office_city", object="上海", modality="historical_fact",
        start_expression="2026-05-10", transition=transition(change_expression="由北京变为上海",
        evidence_text=text, single_change_evidence=text, scope_start_expression="2026-05-10"))
    ext, _ = extractor([extraction(raw)])
    item, = ext.extract(episode("office", text, timestamp(6))).candidates
    assert item.fact.object == "上海"
    assert item.raw.transition.event_date_expression == "2026-05-10"
    assert item.raw.transition.single_change_evidence is None
    assert item.original["transition"]["single_change_evidence"] == text


def test_retention_false_for_grounded_valuable_update_is_confirm_not_overwrite(request_factory):
    old = request_factory("old", predicate="primary_residence", object="北京", modality="current_fact", valid_from=date(2026, 1, 1)).candidate
    sem = SemanticAnalysis(intent="replace", retain=False, target_fact_id=old.fact_id,
        evidence_text="我现在住上海", relations=(RelationAssessment(fact_id=old.fact_id, relation="contradictory"),))
    request = request_factory("new", predicate="primary_residence", object="上海", source_text="我现在住上海",
                              modality="current_fact", analysis=sem, valid_from=None)
    from temporal_memory.contracts.inference import ExtractionEvidence
    request = request.model_copy(update={"extraction_evidence": ExtractionEvidence(evidence_text="我现在住上海")})
    assert CompatibilityPolicy(POLICY).decide(request, (old,)).action == UpdateAction.IGNORE
    assert RetentionPolicy(POLICY).decide(request, (old,)).action == UpdateAction.CONFIRM
    assert request.analysis.retain is False
    assert old.valid_to is None


def test_legitimate_nonretention_and_legacy_runtime_stay_available(request_factory):
    request = request_factory("ignore", analysis=SemanticAnalysis(retain=False))
    assert RetentionPolicy(POLICY).decide(request, ()).action == UpdateAction.IGNORE
    template = load_settings("configs/assertion.runtime.v2.json")
    with AssertionStore() as store:
        legacy = build_pipeline(store, template, MockChatBackend([]), MockEmbeddingBackend({}))
        assert type(legacy.extractor) is AssertionExtractor
        assert type(legacy.analyzer) is CompatibilityAnalyzer


def test_new_prompt_retention_reason_and_original_false_are_audited():
    text = "我现在唯一的主要居住城市是上海。"
    with AssertionStore() as store:
        pipe, backend = service(store, [extraction(memory(text, predicate="primary_residence", object="上海",
            modality="current_fact")), retained(retain=False)])
        pipe.process(episode("retain", text, timestamp(6)), processed_at=timestamp(6))
        reply = json.loads(store.attempts("u")[-1].response_text)
        assert reply["retain"] is False and reply["retention_reason"] == "durable_assertion"
        assert "新 candidate" in backend.calls[-1][0]["content"]
        assert isinstance(store.assertions("u")[0], LayeredAssertionRecord)


def test_missing_auxiliary_fields_are_recorded_without_relaxing_wire_schema():
    raw = memory()
    for key in ("transition", "current_observation", "observation_evidence"):
        raw.pop(key)
    ext, backend = extractor([extraction(raw)])
    item, = ext.extract(episode("missing-aux", "我喜欢茶", timestamp(3))).candidates
    assert item.original == raw
    assert len(item.issues) == 3
    schema = json.loads(backend.calls[0][0]["content"].split("JSON Schema:\n")[1])
    assert "transition" in schema["$defs"]["LayeredMemory"]["required"]
    assert schema["$defs"]["LayeredMemory"]["additionalProperties"] is False


def test_partial_extraction_preserves_valid_item_and_quarantines_count_as_place():
    first = movement()
    second = memory("从2月到现在这段时间里只搬过这一次", predicate="primary_residence", object="一次",
                    modality="historical_fact")
    ext, _ = extractor([extraction(first, second)], object_kinds={"primary_residence": "place"})
    notes = []
    ext.generator.observer = lambda trace, response, diagnostics: notes.append(diagnostics)
    result = ext.extract(episode("partial", first["evidence_text"], timestamp(7)))
    assert len(result.candidates) == 1
    assert result.candidates[0].fact.object == "上海"
    assert notes[0]["rejected_items"] == [{"index": 1, "code": "object_kind_mismatch", "field": "memories.1.object"}]


def test_native_v3_transition_keeps_action_and_date_as_separate_grounded_fields():
    raw = movement()
    raw["transition"] |= dict(event_date_expression="2026-05-13", scope_start_expression="2月",
        scope_end_expression="现在", constraint_evidence="从2月到现在这段时间里只搬过这一次")
    ext, _ = extractor([extraction(raw)])
    item, = ext.extract(episode("native", raw["evidence_text"], timestamp(7))).candidates
    assert item.transition_origin == "model"
    assert item.issues == ()
    assert item.raw.transition.change_expression == "从北京搬到上海"
    assert item.raw.transition.event_date_expression == "2026-05-13"
    assert item.original == raw


@pytest.mark.parametrize("changes", [
    {"start_expression": None},
    {"start_expression": "2026-08-13", "evidence_text": "我在2026-08-13从北京搬到上海"},
])
def test_unsafe_transition_dates_disable_inference_but_not_assertion(changes):
    raw = movement(**changes)
    raw["transition"] = transition(evidence_text=raw["evidence_text"])
    text = raw["evidence_text"]
    ext, _ = extractor([extraction(raw)])
    item, = ext.extract(episode("unsafe-date", text, timestamp(7))).candidates
    assert item.raw.transition is None
    assert item.fact.object == "上海"


def test_unrelated_person_unique_change_cannot_supply_scope():
    raw = movement(evidence_text="我在2026-05-13从北京搬到上海。另外，小李从2月到现在只搬过这一次。")
    ext, _ = extractor([extraction(raw)])
    item, = ext.extract(episode("other-person", raw["evidence_text"], timestamp(7))).candidates
    assert item.raw.transition.single_change_evidence is None


def test_s6_unknown_evidence_includes_unaccepted_assertions_with_budget_and_cutoff():
    text1 = "从2026年2月起到今天，我唯一的主要居住城市一直是北京。"
    text2 = "我现在唯一的主要居住城市是上海。"
    with AssertionStore() as store:
        for i, text, value, at in ((1, text1, "北京", timestamp(3)), (2, text2, "上海", timestamp(6))):
            ext, _ = extractor([extraction(memory(text, predicate="primary_residence", object=value,
                modality="current_fact"))])
            source = episode(str(i), text, at)
            item, = ext.extract(source).candidates
            # Deliberately no accepted fact. Assertions remain usable as claims.
            with store.transaction():
                store.add_episode(source)
                store.add_assertion(LayeredExtractor._record(source, item.raw, item.original, item.issues,
                    item.resolutions, item.observation_origin, item.transition_origin, 0, at))
        view = AssertionHistory(store, single_valued_predicates={"primary_residence"})
        result = view.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6))
        assert result.status == "unknown" and result.evidence_episode_ids == ("1", "2")
        assert store.list_latest("u") == ()
        before = view.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(3))
        assert before.evidence_episode_ids == ("1",)
        tight = AssertionHistory(store, single_valued_predicates={"primary_residence"}, context_char_budget=1)
        limited = tight.at("u", "user", "primary_residence", date(2026, 5, 22), known_at=timestamp(6))
        assert limited.status == "unknown" and limited.evidence_episode_ids == ()


def test_v3_store_can_read_existing_v2_payloads_and_p4_sees_only_accepted_facts(tmp_path):
    from test_assertion_repairs import pipeline
    path = tmp_path / "mixed.sqlite3"
    with AssertionStore(path) as store:
        old, _ = pipeline(store, [extraction(memory()), analysis()])
        source = episode("legacy", "我喜欢茶", timestamp(3))
        old.process(source, processed_at=source.created_at)
        facts_before = store.list_latest("u")
    with AssertionStore(path) as store:
        assert store.assertions("u")[0].protocol_version == "assertion-memory-v2"
        assert store.list_latest("u") == facts_before
        assert store._connection.execute("PRAGMA user_version").fetchone()[0] == 2
        config = load_settings("configs/assertion.runtime.v3.json")
        pipe = build_pipeline(store, config, MockChatBackend([]), MockEmbeddingBackend({}))
        assert isinstance(pipe, LayeredMemoryPipeline)


def test_durable_v3_remains_idempotent_and_raw_source_is_immutable():
    with AssertionStore() as store:
        pipe, backend = service(store, [extraction(memory()), retained()])
        source = episode("idempotent", "我喜欢茶", timestamp(3))
        first = pipe.process(source, processed_at=source.created_at)
        assert pipe.process(source, processed_at=timestamp(4)) == first
        assert len(store.assertions("u")) == 1 and len(backend.calls) == 2
        assert store.assertions("u")[0].raw_memory == memory()


def test_replay_saved_real_replies_reports_partial_failures_without_rescoring(tmp_path, monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    verifier = importlib.import_module("verify_layered_repairs")
    root = Path(__file__).resolve().parents[1]
    result = verifier.run(root, root / "experiments/fixtures/assertion_v3/saved_replies_v1.json", None, tmp_path / "replay")
    assert len(result["attempts"]) == 16
    assert result["event_status_before"] == {"valid": 8, "rejected": 4}
    assert result["event_status_after"] == {"valid": 11, "partial": 1}
    assert result["assertion_count"] == 14
    assert result["formal_p5_score"] is False
    assert result["additional_qwen_calls"] == result["additional_bge_calls"] == 0
    changed = [p for p in result["policy_replay"] if p["before"]["action"] != p["after"]["action"]]
    assert len(changed) == 3
    assert all(p["raw_retain"] is False and p["after"]["action"] == "CONFIRM" for p in changed)
    answers = {q["query_id"]: q for q in result["structured_history_queries"]}
    assert answers["TM-S6-001-Q3"]["answer"]["value"] == "上海"
    assert answers["TM-S6-001-Q5"]["answer"]["value"] == "北京"
    for identifier in ("TM-S6-001-Q2", "TM-S6-001-Q4"):
        assert answers[identifier]["answer"]["status"] == "unknown"
        assert answers[identifier]["evidence_event_ids"] == ["TM-S6-001-E1", "TM-S6-001-E2"]


def test_saved_reply_tampering_is_rejected(tmp_path, monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    verifier = importlib.import_module("verify_layered_repairs")
    root = Path(__file__).resolve().parents[1]
    fixture = json.loads((root / "experiments/fixtures/assertion_v3/saved_replies_v1.json").read_text(encoding="utf-8"))
    fixture["scenes"][0]["trace"]["model_attempts"][0]["response_text"] += " "
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="response hash mismatch"):
        verifier.run(root, tampered, None, tmp_path / "bad-replay")


def test_invalid_base_item_type_is_quarantined_without_relaxing_other_base_items():
    ext, _ = extractor([extraction(memory(), memory(uncertain="false"))])
    notes = []
    ext.generator.observer = lambda trace, response, diagnostics: notes.append(diagnostics)
    result = ext.extract(episode("typed-partial", "我喜欢茶", timestamp(3)))
    assert len(result.candidates) == 1
    assert notes[0]["rejected_items"][0]["code"] == "base_schema_validation_failed"


def test_mock_command_accepts_v3_config_without_reading_env_or_calling_api(tmp_path, monkeypatch):
    import importlib
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    command = importlib.import_module("run_assertion_memory")
    source = episode("cli", "我现在住南京。", timestamp(3))
    payload = {"version": "manual-v3-probe", "episodes": [source.model_dump(mode="json")],
        "mock_replies": [extraction(memory(source.source_text, predicate="primary_residence", object="南京", modality="current_fact")), retained()]}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = command.run(load_settings("configs/assertion.runtime.v3.json"), path, tmp_path / "result")
    assert result["memory_protocol"] == "assertion-v3"
    assert result["mock_chat_calls"] == 2 and result["additional_real_model_calls"] == 0
    assert result["assertions"][0]["raw_memory"]["current_observation"] is False
    assert result["assertions"][0]["current_observation"] is True
