"""V3 protocol gates: controlled observations first, no model service calls."""

import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory.evaluation.data import blind_projection
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.reliable import (
    Condition, action_metrics, compare_conditions, condition_of, evidence_verdict,
    extraction_verdict, query_summary, score_query_v3, state_verdict, typed_object,
)
from temporal_memory.evaluation.reliable_regression import (
    POLICY_CASES, PROTOCOL, controlled_policy_regression, digest,
    freeze_policy_contexts, load_protocol, read, score_extraction, score_states, write_new,
)
from temporal_memory.evaluation.runner import QueryPrediction, QueryReply, run_queries


ROOT = Path(__file__).resolve().parents[1]
UNCONDITIONAL = {"kind": "unconditional", "text": None}
UNKNOWN = {"kind": "unknown", "text": None}
TIME = "2026-05-25T10:00:00+08:00"


@pytest.fixture(scope="module")
def protocol():
    return load_protocol(ROOT)


def condition(text):
    return {"kind": "known", "text": text}


@pytest.mark.parametrize("left,right,result", [
    (UNKNOWN, UNKNOWN, None), (UNKNOWN, UNCONDITIONAL, None),
    (condition("at work"), UNKNOWN, None),
    (UNCONDITIONAL, UNCONDITIONAL, True),
    (condition("at work"), condition("at work"), True),
    (condition("at work"), condition("at home"), False),
    (condition("at work"), UNCONDITIONAL, False),
])
def test_conditions_are_three_valued(left, right, result):
    assert compare_conditions(left, right) is result


@pytest.mark.parametrize("raw", [{}, {"condition": None}, {"condition": ""}])
def test_legacy_null_condition_is_unknown(raw):
    assert condition_of(raw).kind == "unknown"


@pytest.mark.parametrize("spec", [
    {"kind": "known"}, {"kind": "known", "text": " "},
    {"kind": "unknown", "text": "at work"}, {"kind": "other"},
])
def test_invalid_condition_rejected(spec):
    with pytest.raises(ValidationError):
        Condition.model_validate(spec)


def extraction_pair():
    ref = {"subject": "user", "predicate": "primary_office_city", "object": "Shanghai",
           "event_id": "E2", "assertion_family": "fact", "raw_modalities": ["current_fact"],
           "condition_spec": UNCONDITIONAL,
           "event_time": {"kind": "date", "value": "2026-05-10"},
           "target_time": {"kind": "unknown", "value": None},
           "valid_from": "2026-05-10", "valid_to": None}
    raw = {"subject": "user", "predicate": "primary_office_city", "object": "Shanghai",
           "modality": "current_fact", "condition_spec": UNCONDITIONAL,
           "valid_from": "2026-05-10", "valid_to": None, "recorded_at": TIME}
    return ref, raw


def extract(ref, raw, **kwargs):
    return extraction_verdict(ref, raw, source_event_id="E2", recorded_at=TIME, **kwargs)


def test_correct_fact_and_three_time_axes_are_immutable():
    ref, raw = extraction_pair()
    frozen = copy.deepcopy(raw)
    assert extract(ref, raw)["strict_verified"] is True
    assert raw == frozen
    raw["recorded_at"] = "2026-05-26T10:00:00+08:00"
    result = extract(ref, raw)
    assert result["fields"]["record_time"] is False
    assert result["fields"]["event_time"] is True


def test_fact_misread_as_plan_fails_even_with_same_triple_and_day():
    ref, raw = extraction_pair()
    raw["modality"] = "current_plan"
    result = extract(ref, raw)
    assert result["fields"]["modality"] is False
    assert result["fields"]["event_time"] is False
    assert result["fields"]["target_time"] is False
    assert result["semantic_verified"] is False
    assert result["raw_modality"] == "current_plan"


def test_uncertainty_flag_does_not_invent_speculation():
    ref, raw = extraction_pair()
    result = extract(ref, raw, uncertain=True)
    assert result["observed_family"] == "unknown"
    assert result["fields"]["modality"] is None
    assert result["semantic_verified"] is None


def test_unknown_and_different_conditions_cannot_pass_extraction():
    ref, raw = extraction_pair()
    raw.pop("condition_spec")
    raw["condition"] = None
    assert extract(ref, raw)["semantic_verified"] is None
    raw["condition"] = "at home"
    assert extract(ref, raw)["semantic_verified"] is False


def test_year_is_typed_comparison_only_and_not_january_first():
    ref, raw = extraction_pair()
    ref.update(predicate="certificate_award_year", object="2023年", raw_modalities=None,
               event_time={"kind": "year", "value": 2023}, valid_from=None)
    raw.update(predicate="certificate_award_year", object="2023", modality="historical_fact", valid_from=None)
    frozen = copy.deepcopy(raw)
    result = extract(ref, raw)
    assert result["fields"]["object_literal"] is False
    assert result["fields"]["object_typed"] is True
    assert result["fields"]["event_time"] is True
    assert result["semantic_verified"] is True and result["strict_verified"] is False
    assert result["raw_subtype_ambiguous"] is True and raw == frozen
    raw["valid_from"] = "2023-01-01"
    assert extract(ref, raw)["fields"]["valid_bounds"] is False
    assert typed_object("likes_language", "2023年") == "2023年"
    assert typed_object("certificate_award_year", True) is True


def state_pair():
    ref, raw = extraction_pair()
    ref.update(modality="current_fact", expected_valid_from="2026-05-10", expected_valid_to=None,
               expected_status="current", required_source_event_ids=["E2"])
    raw["status"] = "current"
    return ref, raw


def state(ref, raw, **kwargs):
    options = {"source_ids": ["E2"], "visible_source_ids": ["E1", "E2"],
               "known_at": TIME, "written_at": TIME}
    return state_verdict(ref, raw, **(options | kwargs))


@pytest.mark.parametrize("field,value", [
    ("modality", "current_plan"), ("condition_spec", condition("at home")),
    ("valid_from", "2026-05-11"), ("valid_to", "2026-06-01"),
    ("status", "historical"), ("object", "Beijing"),
])
def test_state_requires_all_fields(field, value):
    ref, raw = state_pair()
    assert state(ref, raw)["verified"] is True
    raw[field] = value
    assert state(ref, raw)["verified"] is False


def test_state_unknown_is_not_verified_or_invented_equal():
    ref, raw = state_pair()
    raw.pop("condition_spec")
    assert state(ref, raw)["verified"] is None
    ref["condition_spec"] = UNKNOWN
    assert state(ref, raw)["verified"] is None
    assert state(ref, None)["verified"] is False


@pytest.mark.parametrize("options", [
    {"source_ids": []}, {"source_ids": ["E2", "E3"]},
    {"written_at": "2026-05-26T10:00:00+08:00"},
])
def test_state_rejects_missing_future_sources_and_late_revision(options):
    ref, raw = state_pair()
    assert state(ref, raw, **options)["verified"] is False


def evidence_ref():
    return {"sufficient_groups": [{"event_ids": ["E1", "E2"]}, {"event_ids": ["E3"]}],
            "relevant_event_ids": ["E1", "E2", "E3"]}


@pytest.mark.parametrize("citations,accepted,recall", [
    (["E1"], False, .5), (["E1", "E2"], True, 1),
    (["E3"], True, 1), (["E1", "E3"], True, 1), ([], False, 0),
])
def test_evidence_is_and_within_or_between(citations, accepted, recall):
    result = evidence_verdict(evidence_ref(), citations, {"E1", "E2", "E3", "E4"})
    assert result["accepted"] is accepted and result["group_recall"] == recall


def test_unrelated_and_future_evidence_invalidate_support():
    unrelated = evidence_verdict(evidence_ref(), ["E3", "E4"], {"E1", "E2", "E3", "E4"})
    assert unrelated["jointly_sufficient"] and not unrelated["accepted"]
    assert unrelated["precision"] == .5 and unrelated["status"] == "unrelated_evidence"
    future = evidence_verdict(evidence_ref(), ["E3", "E5"], {"E1", "E2", "E3", "E4"})
    assert future["f1"] == 0 and future["status"] == "protocol_error"


def test_gold_groups_must_also_obey_known_as_of():
    with pytest.raises(ValueError, match="non-visible"):
        evidence_verdict(evidence_ref(), [], {"E1", "E2"})


def test_approval_audit_pins_exact_19_and_scopes(protocol):
    p, _, cases = protocol
    assert len(p["queries"]) == len(set(p["approval_audit"]["approved_query_ids"])) == 19
    assert len(cases) == 304
    assert p["approval_audit"]["protocol_version"] == "phase5-user-ratified-answer-scope-v2"
    assert p["approval_audit"]["approved_scopes"] == ["answer_accuracy", "refusal", "visible_source_legality"]
    assert not p["approval_audit"]["scope_changed"]
    assert "TM-S3-001-Q4" not in p["approval_audit"]["approved_query_ids"]


def test_mock_correct_wrong_missing_are_separate_and_keep_denominator(protocol):
    p, _, cases = protocol
    refs = {q["query_id"]: q for q in p["queries"]}
    case = cases["TM-S1-001-Q2"]
    class Correct:
        def answer(self, query):
            assert "expected" not in query.model_dump()
            return QueryReply(status="ok", answer_kind="SET", value=["Python", "Go"],
                              evidence_event_ids=(query.available_evidence[-1].event_id,))
    pred = run_queries((case,), Correct())[0]
    ref = refs[case.query_id]
    assert score_query_v3(case, ref["answer_reference"], ref, pred)["supported_answer_correct"]
    wrong = pred.model_copy(update={"value": ["Python"]})
    assert not score_query_v3(case, ref["answer_reference"], ref, wrong)["answer_correct"]
    rows = [score_query_v3(cases[qid], r["answer_reference"], r, pred if qid == case.query_id else None) for qid, r in refs.items()]
    summary = query_summary(rows)
    assert summary["answer_accuracy"] == {"numerator": 1, "denominator": 19, "value": 1 / 19}
    assert summary["execution_status"] == {"missing": 18, "ok": 1}


def test_all_unknown_does_not_create_high_score(protocol):
    p, _, cases = protocol
    rows = []
    for ref in p["queries"]:
        pred = QueryPrediction(query_id=ref["query_id"], status="ok", answer_kind="UNKNOWN", elapsed_ms=0)
        rows.append(score_query_v3(cases[pred.query_id], ref["answer_reference"], ref, pred))
    summary = query_summary(rows)
    assert summary["answer_accuracy"]["value"] < .5
    assert summary["supported_answer_accuracy_diagnostic"]["value"] == 0
    assert summary["wrong_refusal_rate"]["value"] == 1
    assert summary["answer_coverage"]["value"] == 0


@pytest.mark.parametrize("status", ["api_error", "parse_error", "system_error", "not_supported"])
def test_execution_failure_is_not_semantic_refusal_or_confirm(protocol, status):
    p, _, cases = protocol
    ref = next(q for q in p["queries"] if q["query_id"] == "TM-S6-001-Q4")
    pred = QueryPrediction(query_id=ref["query_id"], status=status, elapsed_ms=0)
    score = score_query_v3(cases[pred.query_id], ref["answer_reference"], ref, pred)
    assert score["status"] == status and not score["refused"] and not score["answer_correct"]


def test_s6_future_e3_invalidates_even_correct_unknown(protocol):
    p, _, cases = protocol
    ref = next(q for q in p["queries"] if q["query_id"] == "TM-S6-001-Q4")
    case = cases[ref["query_id"]]
    assert {e.event_id for e in case.query.available_evidence} == {"TM-S6-001-E1", "TM-S6-001-E2"}
    pred = QueryPrediction(query_id=case.query_id, status="ok", answer_kind="UNKNOWN", elapsed_ms=0,
                           evidence_event_ids=("TM-S6-001-E3",))
    scored = score_query_v3(case, ref["answer_reference"], ref, pred)
    assert scored["status"] == "protocol_error" and not scored["answer_correct"]


def test_future_text_and_gold_changes_do_not_change_earlier_query(protocol):
    _, rows, _ = protocol
    raw = copy.deepcopy(rows["TM-S6-001"])
    before = {c.query_id: c for c in requests_from_scenario(blind_projection(raw))}
    raw["events"][2]["text"] = "Future evidence must remain invisible"
    for cp in raw["checkpoints"]:
        for query in cp["queries"]:
            query["expected"] = {"answer_kind": "SCALAR", "value": "POISONED GOLD"}
    after = {c.query_id: c for c in requests_from_scenario(blind_projection(raw))}
    assert before["TM-S6-001-Q4"] == after["TM-S6-001-Q4"]


def test_controlled_policy_all_six_labels_are_distinct():
    result = controlled_policy_regression(ROOT)
    assert len(result["details"]) == 12 and all(r["passed"] for r in result["details"])
    assert result["controlled_fixture_macro_f1"] == 1
    labels = ["ADD", "MERGE", "SUPERSEDE", "COEXIST", "CONFIRM", "IGNORE"]
    changed = ["COEXIST", "MERGE", "SUPERSEDE", "ADD", "CONFIRM", "IGNORE"]
    assert action_metrics(labels, changed)["accuracy"]["numerator"] == 4
    assert action_metrics(labels, labels[:-1] + ["MISSING"])["accuracy"]["denominator"] == 6
    with pytest.raises(ValueError):
        action_metrics(labels, labels[:-1])
    with pytest.raises(ValueError):
        action_metrics(["RETAIN"], ["IGNORE"])


def test_protocol_edit_cannot_expand_subset_or_change_gold(protocol, monkeypatch):
    p, _, _ = protocol
    import temporal_memory.evaluation.reliable_regression as module
    original_read = module.read
    for field in ("query_id", "answer_reference", "known_as_of"):
        changed = copy.deepcopy(p)
        changed["queries"][0][field] = {"answer_kind": "SCALAR", "value": "changed"} if field == "answer_reference" else "changed"
        monkeypatch.setattr(module, "read", lambda path, changed=changed: changed if Path(path).name == Path(PROTOCOL).name else original_read(path))
        with pytest.raises(ValueError):
            module.load_protocol(ROOT)


@pytest.mark.parametrize("field,value", [
    ("approved_scopes", ["answer_accuracy", "evidence_f1"]),
    ("protocol_version", "invented"), ("scope_changed", True),
])
def test_approval_authority_cannot_be_expanded(protocol, monkeypatch, field, value):
    p, _, _ = protocol
    import temporal_memory.evaluation.reliable_regression as module
    original_read = module.read
    changed = copy.deepcopy(p)
    changed["approval_audit"][field] = value
    monkeypatch.setattr(module, "read", lambda path: changed if Path(path).name == Path(PROTOCOL).name else original_read(path))
    with pytest.raises(ValueError, match="approved scope"):
        module.load_protocol(ROOT)


def test_write_contexts_use_revision_ids_even_with_equal_write_times():
    fixtures = read(ROOT / POLICY_CASES)["cases"]
    add = copy.deepcopy(next(f for f in fixtures if f["unit_id"] == "add-empty")["request"])
    second = copy.deepcopy(add)
    second["request_id"] = "second"
    second["candidate"]["fact_id"] = "newer"
    fact = add["candidate"] | {"retired_at": None, "supersedes_fact_id": None}
    trace = {"states": [{"after_event_id": "E1", "versioned": {"histories": {
        "new": [{"revision": 1, "update_id": add["request_id"], "written_at": TIME, "fact": fact}],
    }}}], "writes": [
        {"event_id": "E1", "request": add, "outcome": {"policy_config": fixtures[0]["policy_config"], "event": {"action": "ADD", "affected_fact_ids": []}}},
        {"event_id": "E1", "request": second, "outcome": {"policy_config": fixtures[0]["policy_config"], "event": {"action": "MERGE", "affected_fact_ids": ["new"]}}},
    ]}
    code = {p: digest(ROOT / p) for p in ("src/temporal_memory/memory/policy.py", "src/temporal_memory/memory/manager.py")}
    result = freeze_policy_contexts(trace, code, ROOT)
    assert result["checked"] == result["consistent"] == 2
    assert result["contexts"][0]["candidates"] == []
    assert len(result["contexts"][1]["candidates"]) == 1
    trace["writes"][1]["outcome"]["event"]["action"] = "ADD"
    assert freeze_policy_contexts(trace, code, ROOT)["consistent"] == 1
    assert freeze_policy_contexts(trace, {}, ROOT)["status"] == "incompatible_frozen_policy_version"


def test_new_artifacts_refuse_overwriting(tmp_path):
    target = tmp_path / "report.json"
    write_new(target, {"value": 1})
    with pytest.raises(FileExistsError):
        write_new(target, {"value": 2})
    assert read(target) == {"value": 1}


def test_state_uses_only_revisions_known_at_cutoff_and_requires_history():
    ref, raw = state_pair()
    ref.update(unit_id="state", checkpoint_id="CP1", origin_event_id="E2", minimum_versions=1)
    raw.update(source_episode_id="opaque")
    later = dict(raw, status="historical", valid_to="2026-06-01")
    trace = {"source_map": {"opaque": "E2"}, "states": [{"checkpoint_id": "CP1", "versioned": {
        "histories": {"fact": [{"revision": 1, "written_at": TIME, "fact": raw},
                                {"revision": 2, "written_at": "2026-06-05T10:00:00+08:00", "fact": later}]},
        "sources": {"fact": ["opaque"]}}}]}
    row = {"checkpoints": [{"checkpoint_id": "CP1", "knowledge_cutoff": TIME, "available_event_ids": ["E2"]}],
           "events": [{"event_id": "E2", "recorded_at": TIME}]}
    result = score_states(trace, [ref], row, "versioned")
    assert result["verified"] == 1
    ref["minimum_versions"] = 2
    result = score_states(trace, [ref], row, "versioned")
    assert result["verified"] == 0 and result["details"][0]["fields"]["minimum_versions"] is False


def test_wrong_subject_is_not_auto_normalized_or_counted_as_absent_response():
    ref, raw = extraction_pair()
    ref.update(reference_id="claim", record_time=TIME)
    raw.update(subject="another person", source_episode_id="opaque")
    trace = {"source_map": {"opaque": "E2"}, "writes": [{"event_id": "E2", "request": {
        "candidate": raw, "analysis": {"uncertain": False}}}]}
    result = score_extraction(trace, [ref])
    assert result["missing"] == 1 and len(result["extra_candidates"]) == 1
    assert result["details"][0]["event_execution_error"] is None
    assert "not necessarily an absent model response" in result["details"][0]["meaning"]
