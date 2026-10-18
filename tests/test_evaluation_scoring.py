import copy
from pathlib import Path

import pytest

from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.runner import CallObservation, QueryPrediction, QueryReply, UnsupportedAdapter, run_queries
from temporal_memory.evaluation.scoring import score_queries, summarize_calls


ARCHIVE = Path(__file__).resolve().parents[1] / "data/TemporalMemory-Eval-v0.1.0.zip"


@pytest.fixture
def dataset():
    if not ARCHIVE.is_file():
        pytest.skip("optional original diagnostic archive is absent")
    return ArchiveDataset(ARCHIVE)


def all_cases(dataset):
    return tuple(case for row in dataset.rows("blind", "dev") for case in requests_from_scenario(row))


def test_all_unknown_cannot_score_well_on_answerable_queries(dataset):
    class Unknown:
        def answer(self, query):
            return QueryReply(status="ok", answer_kind="UNKNOWN")
    predictions = run_queries(all_cases(dataset), Unknown())
    report = score_queries(dataset, "dev", predictions)
    metrics = report["diagnostic_metrics"]
    assert metrics["accuracy"]["value"] < .5
    assert metrics["correct_refusal_rate"]["value"] == 1
    assert metrics["wrong_refusal_rate"]["value"] == 1
    assert metrics["answer_coverage"]["value"] == 0
    assert report["track_a_metrics"] is None and report["full_query_count"] == 304
    assert report["capability_coverage"]["value"] is None and report["review_complete"] is False


def test_not_supported_is_not_counted_as_correct_unknown(dataset):
    predictions = run_queries(all_cases(dataset), UnsupportedAdapter())
    report = score_queries(dataset, "dev", predictions)
    assert report["diagnostic_metrics"]["accuracy"]["value"] == 0
    assert report["diagnostic_metrics"]["correct_refusal_rate"]["value"] == 0
    assert report["diagnostic_metrics"]["execution_status"] == {"not_supported": 304}


def test_missing_predictions_keep_denominators_and_empty_run_has_no_metrics(dataset):
    empty = score_queries(dataset, "dev", ())
    assert empty["diagnostic_metrics"] is None and empty["submitted_predictions"] == 0
    case = all_cases(dataset)[0]
    prediction = QueryPrediction(query_id=case.query_id, status="ok", answer_kind="SET", value=["Python"], elapsed_ms=0.0)
    report = score_queries(dataset, "dev", (prediction,))
    assert report["diagnostic_metrics"]["accuracy"]["denominator"] == 304
    assert report["diagnostic_metrics"]["execution_status"]["missing"] == 303
    assert report["uncomputed_metrics"] and report["formal_experiment"] is False


def test_future_citation_is_invalid_even_when_unknown_answer_matches(dataset):
    prediction = QueryPrediction(query_id="TM-S6-001-Q4", status="ok", answer_kind="UNKNOWN", elapsed_ms=0.0,
                                 evidence_event_ids=("TM-S6-001-E3",))
    report = score_queries(dataset, "dev", (prediction,))
    row = next(row for row in report["details"] if row["query_id"] == prediction.query_id)
    assert row["status"] == "protocol_error" and row["correct"] is False


def test_reviews_must_pin_source_and_cannot_approve_partial_protocol(dataset):
    prediction = QueryPrediction(query_id="TM-S1-001-Q1", status="ok", answer_kind="SET", value=["Python"], elapsed_ms=0.0)
    review = {"archive_sha256": dataset.sha256, "protocol_version": "test-only",
              "queries": [{"query_id": prediction.query_id, "support_status": "SUPPORTED", "track_a_eligible": True,
                           "review_status": "approved", "reviewer": "unit-test-reviewer", "review_date": "2026-10-17",
                           "reason": "test-only complete compatibility", "adapter_version": "test-only"}]}
    report = score_queries(dataset, "dev", (prediction,), reviews=review)
    assert report["track_a_approved_count"] == 1 and report["track_a_metrics"]["accuracy"]["value"] == 1
    assert report["full_query_count"] == 304 and report["capability_coverage"]["numerator"] == 1
    bad = copy.deepcopy(review)
    bad["queries"][0]["support_status"] = "PARTIAL"
    with pytest.raises(ValueError, match="complete reviewed"):
        score_queries(dataset, "dev", (prediction,), reviews=bad)
    bad = copy.deepcopy(review)
    bad["archive_sha256"] = "wrong"
    with pytest.raises(ValueError, match="pin this source"):
        score_queries(dataset, "dev", (prediction,), reviews=bad)


def test_unknown_and_duplicate_prediction_ids_are_errors(dataset):
    prediction = QueryPrediction(query_id="invented", status="system_error", elapsed_ms=0.0)
    with pytest.raises(ValueError, match="foreign-split"):
        score_queries(dataset, "dev", (prediction,))
    with pytest.raises(ValueError, match="duplicate"):
        score_queries(dataset, "dev", (prediction, prediction))


@pytest.mark.parametrize("kwargs", [
    {"answer_kind": "INTEGER", "value": True},
    {"answer_kind": "BOOLEAN", "value": 1},
    {"answer_kind": "UNKNOWN", "value": "unknown"},
])
def test_prediction_answer_types_are_strict(kwargs):
    with pytest.raises(ValueError):
        QueryReply(status="ok", **kwargs)


def test_call_usage_deduplicates_shared_calls_and_keeps_missing_observations_unknown():
    call = CallObservation(call_id="chat-1", model_id="test", kind="chat", task="extract", status="ok",
                           latency_ms=1.0, prompt_tokens=12, completion_tokens=3)
    embedding = CallObservation(call_id="emb-1", model_id="test", kind="embedding", task="retrieve", status="ok", latency_ms=2.0)
    predictions = [QueryPrediction(query_id="q1", status="not_supported", elapsed_ms=0.0, calls=(call, embedding)),
                   QueryPrediction(query_id="q2", status="not_supported", elapsed_ms=0.0, calls=(call,))]
    summary = summarize_calls(predictions)
    assert summary["actual_calls"] == 2 and summary["by_kind"]["chat"]["prompt_tokens"]["known_sum"] == 12
    assert summary["by_kind"]["embedding"]["total_tokens"]["complete"] is False
    assert summary["total_cost"] is None


def test_call_observation_conflicts_are_not_silently_summed():
    call = CallObservation(call_id="same", model_id="test", kind="chat", task="extract", status="api_error", latency_ms=1.0)
    conflicting = call.model_copy(update={"latency_ms": 2.0})
    predictions = [QueryPrediction(query_id="q", status="api_error", elapsed_ms=0.0, calls=(call, conflicting))]
    with pytest.raises(ValueError, match="conflicting"):
        summarize_calls(predictions)


def test_engineering_supported_units_do_not_inflate_human_reviewed_coverage(dataset):
    review={"archive_sha256":dataset.sha256,"protocol_version":"dev-only", "queries":[{
        "query_id":"TM-S1-001-Q1","support_status":"SUPPORTED","track_a_eligible":False,
        "review_status":"engineering_review"}]}
    report=score_queries(dataset,"dev",(),reviews=review)
    assert report['coverage_counts']['SUPPORTED']==1
    assert report['capability_coverage']['value'] is None
    assert report['capability_coverage']['reviewed_lower_bound']==0
    assert report['track_a_metrics'] is None
