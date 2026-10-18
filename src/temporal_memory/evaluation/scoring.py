"""Result-level query scoring; original event actions are never relabelled."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from temporal_memory.evaluation.data import ArchiveDataset, blind_projection
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.runner import QueryPrediction


CATEGORY_STATUS = {
    "S1": "PARTIAL", "S2": "PARTIAL", "S3": "PARTIAL", "S4": "INCOMPATIBLE_PROTOCOL",
    "S5": "PARTIAL", "S6": "PARTIAL", "S7": "PARTIAL",
}

ANSWER_REVIEW_SCOPES = frozenset({"answer_accuracy", "refusal", "visible_source_legality"})


def answer_scope_metrics(rows):
    """Approved answer diagnostics exclude unapproved evidence-set metrics."""
    metrics = _aggregate(rows)
    for name in ("mean_evidence_precision", "mean_evidence_recall", "mean_evidence_f1", "gold_event_set_coverage_rate"):
        metrics[name] = None
    metrics["evidence_metrics_status"] = "not_approved_alternative_support_sets_pending"
    metrics["source_boundary"] = {
        "submitted_predictions": sum(row["status"] != "missing" for row in rows),
        "protocol_errors": sum(row["status"] == "protocol_error" for row in rows),
        "note": "No boundary error does not establish evidence sufficiency; empty citations are not proof of a complete chain.",
    }
    return metrics


def canonical(value):
    return (type(value).__name__, json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False))


def answer_matches(expected: dict, prediction: QueryPrediction) -> bool:
    if prediction.status != "ok" or prediction.answer_kind != expected["answer_kind"]:
        return False
    if prediction.answer_kind == "SET":
        return {canonical(item) for item in prediction.value} == {canonical(item) for item in expected["value"]}
    return canonical(prediction.value) == canonical(expected["value"])


def fraction(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def percentile(values, proportion):
    return sorted(values)[max(0, math.ceil(len(values) * proportion) - 1)] if values else None


def summarize_calls(predictions):
    calls, cached = {}, 0
    for prediction in predictions:
        for call in prediction.calls:
            if call.cache_hit:
                cached += 1
                continue
            if call.call_id in calls and calls[call.call_id] != call:
                raise ValueError("conflicting call observations")
            calls[call.call_id] = call
    result = {"actual_calls": len(calls), "cache_hits": cached, "by_kind": {}}
    for kind in ("chat", "embedding"):
        selected = [call for call in calls.values() if call.kind == kind]
        fields = {}
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            values = [getattr(call, name) for call in selected if getattr(call, name) is not None]
            fields[name] = {"known_sum": sum(values), "observed_calls": len(values),
                            "total_calls": len(selected), "complete": bool(selected) and len(values) == len(selected)}
        fields.update(count=len(selected), failures=sum(call.status != "ok" for call in selected),
                      p50_latency_ms=percentile([call.latency_ms for call in selected], .5),
                      p95_latency_ms=percentile([call.latency_ms for call in selected], .95))
        result["by_kind"][kind] = fields
    result["api_failure_rate"] = fraction(sum(call.status == "api_error" for call in calls.values()), len(calls))
    result["total_cost"] = (sum(call.cost for call in calls.values()) if calls
                            and all(call.cost is not None and call.currency is not None for call in calls.values())
                            and len({call.currency for call in calls.values()}) == 1 else None)
    result["currency"] = next(iter({call.currency for call in calls.values()})) if result["total_cost"] is not None else None
    return result


def _aggregate(rows):
    count = len(rows)
    return {
        "accuracy": fraction(sum(row["correct"] for row in rows), count),
        "correct_refusal_rate": fraction(sum(row["gold_unknown"] and row["refused"] for row in rows), sum(row["gold_unknown"] for row in rows)),
        "wrong_refusal_rate": fraction(sum(not row["gold_unknown"] and row["refused"] for row in rows), sum(not row["gold_unknown"] for row in rows)),
        "answer_coverage": fraction(sum(row["answered"] for row in rows), count),
        "execution_success_rate": fraction(sum(row["status"] == "ok" for row in rows), count),
        "mean_evidence_precision": sum(row["evidence_precision"] for row in rows) / count if count else None,
        "mean_evidence_recall": sum(row["evidence_recall"] for row in rows) / count if count else None,
        "mean_evidence_f1": sum(row["evidence_f1"] for row in rows) / count if count else None,
        "gold_event_set_coverage_rate": fraction(sum(row["event_set_complete"] for row in rows), count),
        "execution_status": dict(Counter(row["status"] for row in rows)),
    }


def score_queries(dataset: ArchiveDataset, split: str, predictions, *, reviews: dict | None = None):
    predictions = tuple(QueryPrediction.model_validate_json(item.model_dump_json()) for item in predictions)
    by_id = {item.query_id: item for item in predictions}
    if len(by_id) != len(predictions):
        raise ValueError("duplicate predictions")
    cases, expected = {}, {}
    for scenario in dataset.rows("data", split):
        for case in requests_from_scenario(blind_projection(scenario)):
            cases[case.query_id] = case
        for cp in scenario["checkpoints"]:
            for query in cp["queries"]:
                expected[query["query_id"]] = query["expected"]
    if not set(by_id) <= set(cases):
        raise ValueError("prediction refers to unknown or foreign-split query")
    approved = set()
    scopes = None
    if reviews is not None:
        if reviews["archive_sha256"] != dataset.sha256 or not reviews.get("protocol_version"):
            raise ValueError("review sidecar must pin this source and its protocol")
        scopes = reviews.get("approved_metric_scopes")
        if scopes is not None and (not isinstance(scopes, list) or len(scopes) != len(ANSWER_REVIEW_SCOPES)
                                   or set(scopes) != ANSWER_REVIEW_SCOPES):
            raise ValueError("unrecognized or broadened answer-review metric scope")
        reviewed_ids = set()
        for item in reviews["queries"]:
            qid = item["query_id"]
            if qid not in cases or qid in reviewed_ids:
                raise ValueError("review query must be unique and belong to this split")
            reviewed_ids.add(qid)
            if item["support_status"] not in {"SUPPORTED", "PARTIAL", "NOT_SUPPORTED", "INCOMPATIBLE_PROTOCOL"}:
                raise ValueError("invalid support status")
            if item["track_a_eligible"]:
                if (item["support_status"] != "SUPPORTED" or item.get("review_status") != "approved"
                        or not all(item.get(key) for key in ("reviewer", "reason", "adapter_version", "review_date"))):
                    raise ValueError("Track A requires complete reviewed query compatibility")
                approved.add(qid)
    rows = []
    for qid, case in cases.items():
        gold, prediction = expected[qid], by_id.get(qid)
        status = prediction.status if prediction else "missing"
        visible = {event.event_id for event in case.query.available_evidence}
        if prediction and not set(prediction.evidence_event_ids) <= visible:
            status = "protocol_error"
        ok = prediction is not None and status == "ok"
        pred_ids = set(prediction.evidence_event_ids) if ok else set()
        gold_ids = set(gold["evidence_event_ids"])
        hits = len(pred_ids & gold_ids)
        precision = hits / len(pred_ids) if pred_ids else float(not gold_ids and ok)
        recall = hits / len(gold_ids) if gold_ids else float(ok and not pred_ids)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        rows.append({
            "query_id": qid, "scenario_id": case.scenario_id, "category": case.category, "query_type": case.query.query_type,
            "status": status, "correct": bool(ok and answer_matches(gold, prediction)),
            "gold_unknown": gold["answer_kind"] == "UNKNOWN", "refused": bool(ok and prediction.answer_kind == "UNKNOWN"),
            "answered": bool(ok and prediction.answer_kind != "UNKNOWN"), "evidence_precision": precision,
            "evidence_recall": recall, "evidence_f1": f1, "event_set_complete": bool(ok and gold_ids <= pred_ids),
            "support_status": CATEGORY_STATUS[case.category], "track_a_eligible": qid in approved,
        })
    review_map = {item["query_id"]: item for item in reviews["queries"]} if reviews is not None else {}
    for row in rows:
        if row["query_id"] in review_map:
            row["support_status"] = review_map[row["query_id"]]["support_status"]
    groups = {}
    for key in ("category", "query_type", "scenario_id"):
        grouped = defaultdict(list)
        for row in rows:
            grouped[row[key]].append(row)
        groups[key] = {name: _aggregate(items) for name, items in sorted(grouped.items())}
    has_predictions = bool(predictions)
    review_complete = len(review_map) == len(rows) and all(item.get("review_status") == "approved" for item in review_map.values())
    supported = sum(row["support_status"] == "SUPPORTED" for row in rows)
    coverage = fraction(supported, len(rows))
    coverage["reviewed_lower_bound"] = (sum(row["support_status"] == "SUPPORTED" and
        review_map.get(row["query_id"], {}).get("review_status") == "approved" for row in rows) / len(rows)) if rows else None
    if not review_complete:
        coverage["value"] = None
    return {
        "archive_sha256": dataset.sha256, "split": split, "oracle_label_status": "programmatically_derived_unreviewed",
        "evaluation_mode": "stateless_query_framework", "has_predictions": has_predictions,
        "full_query_count": len(rows), "submitted_predictions": len(predictions),
        "track_a_approved_count": len(approved),
        "track_a_metrics": (answer_scope_metrics if scopes is not None else _aggregate)(
            [row for row in rows if row["track_a_eligible"]]) if approved and has_predictions else None,
        "track_a_metric_scopes": scopes,
        "diagnostic_metrics": _aggregate(rows) if has_predictions else None,
        "coverage_counts": dict(Counter(row["support_status"] for row in rows)),
        "reviewed_query_count": sum(item.get("review_status") == "approved" for item in review_map.values()),
        "triaged_query_count": len(review_map), "capability_coverage": coverage,
        "coverage_basis": "category_level_provisional_with_explicit_query_review_overrides",
        "review_complete": review_complete, "formal_experiment": False,
        "by_group": groups if has_predictions else None, "details": rows,
        "call_observations": summarize_calls(predictions),
        "uncomputed_metrics": ["native_action_macro_f1", "actual_wrong_overwrite", "historical_version_integrity",
                               "source_integrity", "expired_fact_use", "path_temporal_legality", "path_sufficiency"],
        "note": "Provisional diagnostics only; event evidence does not establish fact-path sufficiency. No stateful maintenance experiment is implied.",
    }
