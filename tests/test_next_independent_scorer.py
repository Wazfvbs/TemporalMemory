"""Adversarial checks of post-execution scoring; no calls to the system under test."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from temporal_memory_next.evaluation.scorer import score, score_suite
from temporal_memory_next.evaluation.scorer_contracts import EvaluationReport


pytestmark = pytest.mark.next
CLAIM = {"subject": "林", "relation": "居住地", "value": "甲", "modality": "fact", "polarity": "affirmed"}
REFERENCE = {"case_id": "q", "expected_status": "answered", "time_mode": "bitemporal", "claims": [CLAIM],
             "evidence_reference_scope": "complete",
             "sufficient_source_groups": [["s1", "s2"], ["s3"]], "visible_source_ids": ["s1", "s2", "s3"],
             "stale_source_ids": ["obsolete"], "stale_version_ids": ["old"],
             "storage": {"keys": ["residence"], "before": {"residence": "甲"}, "after": {"residence": "甲"}},
             "history": {"v1": {"value": "甲", "source_ids": ["s1"]}}, "sources": {"s1": {"text": "我住在甲"}}}
PREDICTION = {"case_id": "q", "execution": "COMPLETED", "status": "supported", "claims": [CLAIM],
              "source_citations": ["s3"], "version_citations": ["v1"], "elapsed_ms": 10,
              "storage": {"before": {"residence": "甲"}, "after": {"residence": "甲"}},
              "history": {"v1": {"value": "甲", "source_ids": ["s1"], "revision": 1}},
              "sources": {"s1": {"text": "我住在甲", "known_at": "2026-01-01T00:00:00Z"}}}


def case(ref=REFERENCE, pred=PREDICTION):
    return score_suite([ref], [pred] if pred is not None else [])["rows"][0]


def test_all_correct_with_alternative_sufficient_sets_and_unchanged_legacy_summary():
    row = case()
    assert row["outcome"] == "PASS"
    assert row["metrics"]["query_accuracy.bitemporal"]["value"] == 1
    assert row["metrics"]["storage.actual_damage"]["value"] == 0
    assert row["metrics"]["history.completeness"]["value"] == 1
    assert row["best_source_group"] == ["s3"]
    assert case(pred=dict(PREDICTION, source_citations=["s1", "s2"]))["outcome"] == "PASS"
    extra_valid = case(pred=dict(PREDICTION, source_citations=["s1", "s2", "s3"]))
    assert extra_valid["outcome"] == "PASS" and extra_valid["metrics"]["evidence.precision"]["value"] == 1
    assert score("x", SimpleNamespace(status="partial", version_citations=["a", "a"])).version_citation_count == 1
    assert EvaluationReport.model_validate(score_suite([REFERENCE], [PREDICTION])).protocol == "next-independent-scoring-v1"


def test_correct_facts_missing_a_joint_reference_or_inventing_a_future_reference():
    row = case(pred=dict(PREDICTION, source_citations=["s1"]))
    assert row["outcome"] == "FAIL" and row["checks"]["claims"]
    assert row["metrics"]["evidence.precision"]["value"] == 1
    assert row["metrics"]["evidence.recall"]["value"] == .5
    assert row["metrics"]["evidence.f1"]["value"] == pytest.approx(2/3)
    wrong = case(pred=dict(PREDICTION, source_citations=["s3", "obsolete"]))
    assert wrong["outcome"] == "FAIL" and wrong["checks"]["evidence_sufficient"]
    assert wrong["inadmissible_source_ids"] == ["obsolete"]
    assert wrong["metrics"]["stale_fact_misuse"]["value"] == 1
    separate = case(dict(REFERENCE, sufficient_source_groups=[["s1", "a"], ["s2", "b"]],
                         visible_source_ids=["s1", "s2", "a", "b"]),
                    dict(PREDICTION, source_citations=["s1", "s2"]))
    assert separate["outcome"] == "FAIL" and separate["metrics"]["evidence.recall"]["value"] == .5
    with pytest.raises(ValueError, match="reference_source_outside_visible_scope"):
        case(dict(REFERENCE, sufficient_source_groups=[["unavailable"]]))


def test_legal_citation_but_distorted_claim_and_swapped_subjects_are_detected():
    row = case(pred=dict(PREDICTION, claims=[dict(CLAIM, value="乙")]))
    assert row["outcome"] == "FAIL" and row["checks"]["evidence_sufficient"]
    assert row["metrics"]["fact_field.value"]["value"] == 0
    assert row["metrics"]["value.f1"]["value"] == 0
    left = [CLAIM, dict(CLAIM, subject="王", value="乙")]
    right = [dict(CLAIM, value="乙"), dict(CLAIM, subject="王")]
    swapped = case(dict(REFERENCE, claims=left), dict(PREDICTION, claims=right))
    assert swapped["metrics"]["value.f1"]["value"] == 1
    assert not swapped["checks"]["claims"] and swapped["metrics"]["fact_fields"]["value"] < 1


def test_actual_storage_damage_does_not_use_action_labels_or_unobserved_snapshots():
    probe = deepcopy(PREDICTION)
    probe["action"] = "NO_CHANGE"
    probe["storage"]["after"]["residence"] = "乙"
    probe["sources"]["s1"]["text"] = "被改写"
    probe["history"] = {}
    row = case(pred=probe)
    assert row["outcome"] == "FAIL" and row["metrics"]["storage.actual_damage"]["value"] == 1
    assert row["metrics"]["sources.completeness"]["value"] == 0
    assert row["metrics"]["history.completeness"]["value"] == 0
    missing = case(pred=dict(PREDICTION, action="WRONG_OVERWRITE", storage=None))
    assert missing["outcome"] is None and missing["metrics"]["storage.actual_damage"]["status"] == "NOT_SCORED"
    no_write = case(dict(REFERENCE, storage={"keys": ["residence"], "before": {"residence": "甲"},
                                             "after": {"residence": "乙"}}))
    assert no_write["metrics"]["storage.post_state_correct"]["value"] == 0
    assert no_write["metrics"]["storage.actual_damage"]["value"] == 0
    observed = case(dict(REFERENCE, facts=[CLAIM]), dict(PREDICTION, facts=[dict(CLAIM, value="乙")]))
    assert observed["metrics"]["observed.fact_fields"]["value"] == .8
    assert observed["metrics"]["fact_claims.exact"]["value"] == 1
    assert observed["outcome"] == "FAIL"


def test_all_unknown_does_not_buy_coverage_and_correct_unknown_has_its_own_denominator():
    second = dict(REFERENCE, case_id="genuine-gap", expected_status="unknown", claims=[], sufficient_source_groups=[])
    answer = dict(PREDICTION, status="unknown", claims=[], source_citations=[])
    result = score_suite([REFERENCE, second], [answer, dict(answer, case_id="genuine-gap")])
    assert result["outcome_counts"] == {"PASS": 1, "FAIL": 1, "ERROR": 0, "NOT_RUN": 0}
    assert result["metrics"]["answer_coverage.assigned"]["value"] == 0
    assert result["metrics"]["wrong_refusal"]["value"] == 1
    assert result["metrics"]["correct_unknown"]["value"] == 1
    assert result["metrics"]["query_accuracy.bitemporal"]["value"] == .5


def test_missing_prediction_technical_error_capability_and_uncodable_claims_are_distinct():
    refs = [dict(REFERENCE, case_id=str(i)) for i in range(5)]
    preds = [dict(PREDICTION, case_id="0", capability="PARTIAL"),
             {"case_id": "1", "execution": "ERROR", "capability": "SUPPORTED"},
             {"case_id": "2", "execution": "NOT_RUN", "capability": "INCOMPATIBLE_PROTOCOL"},
             dict(PREDICTION, case_id="3", claims=None, capability="NOT_SUPPORTED")]
    result = score_suite(refs, preds)
    assert result["outcome_counts"] == {"PASS": 1, "FAIL": 0, "ERROR": 1, "NOT_RUN": 2}
    assert result["unscored_completed"] == 1
    assert result["rows"][0]["capability"] == "PARTIAL" and result["rows"][0]["outcome"] == "PASS"
    assert result["metrics"]["technical_failure.attempted"]["value"] == pytest.approx(1/3)
    assert result["metrics"]["not_run.assigned"]["value"] == pytest.approx(2/5)
    assert result["metrics"]["query_accuracy.bitemporal"]["denominator"] == 1
    assert result["metrics"]["query_accuracy.current"]["status"] == "NOT_SCORED"
    assert result["unlabelled_capabilities"] == 1
    assert case(pred=None)["outcome"] == "NOT_RUN"
    assert score_suite([], [], audit={"calls": []})["resources"]["cost_status"] == "unknown"


def test_path_requires_contiguity_visible_fact_edges_admissible_versions_and_sufficient_route():
    edges = {"a": {"source": "me", "target": "p", "role": "fact", "memory_id": "ma", "version_id": "va", "source_ids": ["s1"]},
             "b": {"source": "p", "target": "Go", "role": "fact", "memory_id": "mb", "version_id": "vb", "source_ids": ["s2"]}}
    graph = {"edges": edges, "admissible_version_ids": ["va", "vb"], "sufficient_paths": [["a", "b"]],
             "start": "me", "target": "Go"}
    path = {"edge_ids": ["a", "b"], "memory_ids": ["ma", "mb"], "version_ids": ["va", "vb"], "node_ids": ["me", "p", "Go"]}
    score_path = lambda g, p: case(dict(REFERENCE, graph=g), dict(PREDICTION, paths=[p]))
    assert score_path(graph, path)["checks"]["paths"]
    wrong = score_path(graph, dict(path, node_ids=["me", "q", "Go"]))
    assert wrong["metrics"]["path.connected"]["value"] == 0
    hidden = dict(graph, edges={**edges, "b": dict(edges["b"], role="browse_context")})
    assert score_path(hidden, path)["metrics"]["path.legal"]["value"] == 0
    assert score_path(dict(graph, admissible_version_ids=["va"]), path)["metrics"]["path.sufficient"]["value"] == 0
    assert score_path(graph, dict(path, version_ids=["va", "forged"]))["outcome"] == "FAIL"
    assert score_path(dict(graph, sufficient_paths=[["a"]]), path)["metrics"]["path.sufficient"]["value"] == 0
    incomplete = dict(edges, a={"source": "me", "target": "p"})
    unknown = score_path(dict(graph, edges=incomplete), path)
    assert unknown["outcome"] is None and unknown["metrics"]["path.legal"]["status"] == "NOT_SCORED"


def test_costs_percentiles_and_missing_usage_are_not_imputed():
    calls = [{"input_tokens": 100, "output_tokens": 10, "elapsed_ms": 10, "failed": False},
             {"input_tokens": 200, "output_tokens": 20, "elapsed_ms": 30, "failed": True}]
    usage = score_suite([REFERENCE], [PREDICTION],
                        audit={"calls": calls, "input_price_per_million": 2,
                               "output_price_per_million": 4, "currency": "USD"})["resources"]
    assert (usage["calls"], usage["failed_calls"], usage["input_tokens"], usage["output_tokens"]) == (2, 1, 300, 30)
    assert usage["cost"] == pytest.approx(.00072) and usage["currency"] == "USD"
    assert usage["total_tokens"] == 330
    assert usage["call_latency_p50_ms"] == 20 and usage["call_latency_p95_ms"] == 29
    assert usage["case_latency_p50_ms"] == 10
    missing = score_suite([REFERENCE], [PREDICTION], audit={"calls": [dict(calls[0], output_tokens=None)]})["resources"]
    assert missing["output_tokens"] is None and missing["cost"] is None
    assert score_suite([], [])["resources"]["calls"] is None


def test_unlisted_but_visible_citation_depends_on_reference_completeness_and_annotation():
    partial = dict(REFERENCE, visible_source_ids=["s1", "s2", "s3", "other"], evidence_reference_scope="partial")
    pred = dict(PREDICTION, source_citations=["other"])
    row = case(partial, pred)
    assert row["checks"]["evidence_sufficient"] is None and row["checks"]["evidence_relevance"] is None
    assert row["outcome"] is None and row["metrics"]["listed_group.match"]["value"] == 0
    assert row["metrics"]["evidence.precision"]["status"] == "NOT_SCORED"
    assert case(dict(partial, evidence_reference_scope="complete"), pred)["outcome"] == "FAIL"
    assert case(partial, dict(pred, source_citations=[]))["outcome"] == "FAIL"
    assert case(partial, dict(pred, source_citations=["future"]))["outcome"] == "FAIL"
    one_known = case(partial, dict(pred, source_citations=["s3"]))
    assert one_known["outcome"] == "PASS" and one_known["metrics"]["evidence.sufficient"]["value"] == 1
    extra = dict(PREDICTION, source_citations=["s3", "other"])
    assert case(partial, extra)["outcome"] is None
    assert case(dict(partial, evidence_reference_scope="complete"), extra)["outcome"] == "FAIL"


def test_raw_answer_text_and_matching_evidence_cannot_substitute_for_adjudicated_claims():
    claims_unknown = dict(REFERENCE)
    del claims_unknown["claims"]
    text_only = dict(PREDICTION, text="从该记录可以推出林住在乙。", claims=None,
                     result={"evidence": {"records": [CLAIM]}})
    scored = case(claims_unknown, text_only)
    assert scored["checks"]["evidence_sufficient"] and scored["checks"]["citations_admissible"]
    assert scored["checks"]["claims"] is None and scored["outcome"] is None
