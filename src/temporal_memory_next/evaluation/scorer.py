"""Descriptive v1 summaries and independent, observation-based protocol scoring."""

from __future__ import annotations

from dataclasses import dataclass
from collections import Counter
import json

from .query_checks import AnnotatedClaim, AnnotatedPrediction, ExpectedQuery, check_query
from .scorer_contracts import EvaluationReport
from .scorer_metrics import agrees, align_claims, claim_fields, harmonic, path_checks, prf, ratio, resource_usage, store_checks, truth


@dataclass(frozen=True)
class ScoreResult:
    """Descriptive counts only; no claim about correctness or sufficiency."""
    case_id: str
    status: str
    version_citation_count: int
    memory_citation_count: int
    source_citation_count: int
    metric_protocol: str = "next-result-summary-v1"


def score(case_id, result) -> ScoreResult:
    return ScoreResult(case_id=case_id, status=getattr(result, "status", "unknown"),
                       version_citation_count=len(set(getattr(result, "version_citations", ()))),
                       memory_citation_count=len(set(getattr(result, "memory_citations", ()))),
                       source_citation_count=len(set(getattr(result, "source_citations", ()))))


def _status(value):
    return {"answered": "supported", "UNKNOWN": "unknown"}.get(value, value)


def _index(rows):
    items = {}
    for row in rows:
        key = row["case_id"]
        if key in items:
            raise ValueError(f"duplicate_scoring_case:{key}")
        items[key] = row
    return items


def _values(row):
    values = row.get("values")
    if values is None and row.get("claims") is not None:
        values = [claim["value"] for claim in row["claims"]]
    return None if values is None else {json.dumps(value, sort_keys=True, ensure_ascii=False) for value in values}


def _query(ref, pred, metrics):
    expected, status = _status(ref["expected_status"]), _status(pred.get("status"))
    target, observed = ref.get("claims"), pred.get("claims")
    citations = None if pred.get("source_citations") is None else frozenset(pred["source_citations"])
    visible = None if ref.get("visible_source_ids") is None else frozenset(ref["visible_source_ids"])
    groups = ref.get("sufficient_source_groups")
    groups = None if groups is None else [frozenset(group) for group in groups]
    if groups is not None and visible is not None and any(not group <= visible for group in groups):
        raise ValueError(f"reference_source_outside_visible_scope:{ref['case_id']}")
    scope = ref.get("evidence_reference_scope", "partial")
    if scope not in ("partial", "complete"):
        raise ValueError(f"invalid_evidence_reference_scope:{scope}")
    claimed = None
    if target is not None and observed is not None:
        claimed = len(target) == len(observed) and all(agrees(a, b) for a, b in align_claims(target, observed))
    fields = ("subject", "relation", "value", "modality", "polarity")
    if target is not None and observed is not None and any(
        not all(key in claim for key in fields) for claim in (*target, *observed)
    ):
        raise ValueError("annotated_claim_requires_subject_relation_value_modality_polarity")
    checks = {"status": expected == status if status is not None else None, "claims": claimed}
    invalid = sorted(citations - visible) if visible is not None and citations is not None else []
    best, sufficient = None, None
    if groups is not None and citations is not None:
        # Select one complete alternative. Never take partial recall from the union
        # of two insufficient groups. A tie prefers the larger true intersection.
        best = max(groups or [frozenset()], key=lambda g: (
            g <= citations, 2 * len(g & citations) / max(1, len(g) + len(citations)),
            len(g & citations), tuple(sorted(g))))
        sufficient = any(g <= citations for g in groups) if groups else not citations
    if None not in (target, observed, visible, groups, citations) and status in ("supported", "partial", "unknown", "needs_clarification"):
        def annotate(items):
            return frozenset(AnnotatedClaim(**{key: c[key] for key in fields}) for c in items)
        legacy = check_query(ExpectedQuery(annotate(target), tuple(groups), visible, unknown=expected == "unknown"),
                             AnnotatedPrediction("answered" if status == "supported" else status, annotate(observed), citations))
        sufficient = legacy["sufficient"]
        invalid = legacy["inadmissible"]
    # Positive sufficiency is observable from any known complete group. A missing
    # example cannot prove insufficiency while alternative annotations remain open.
    listed_match = sufficient
    if scope == "partial" and (not groups or not sufficient):
        absent_positive_citations = bool(groups) and citations == frozenset() and expected == status == "supported"
        sufficient = False if absent_positive_citations else None
    checks["evidence_sufficient"] = sufficient
    reference_union = set().union(*(groups or ())) if groups is not None else None
    relevance = None
    if citations is not None and reference_union is not None:
        if citations <= reference_union:
            relevance = True
        elif scope == "complete":
            relevance = False
    checks["evidence_relevance"] = relevance
    checks["citations_admissible"] = not invalid if citations is not None and visible is not None else None
    claim_fields(metrics, target, observed)
    prf(metrics, "value", _values(ref), _values(pred))
    if "facts" in ref or "facts" in pred:
        fields = {}
        claim_fields(fields, ref.get("facts"), pred.get("facts"))
        metrics.update({"observed." + k: v for k, v in fields.items()})
        prf(metrics, "observed.value", _values({"claims": ref.get("facts")}), _values({"claims": pred.get("facts")}))
        facts, actual = ref.get("facts"), pred.get("facts")
        checks["observed_facts"] = (len(facts) == len(actual) and all(agrees(a, b) for a, b in align_claims(facts, actual))
                                    if facts is not None and actual is not None else None)
    prf(metrics, "listed_group", best, citations)
    metrics["listed_group.match"] = truth(listed_match)
    if scope == "complete" and citations is not None and reference_union is not None:
        metrics["evidence.precision"] = ratio(len(citations & reference_union), len(citations))
        metrics["evidence.recall"] = metrics["listed_group.recall"]
        metrics["evidence.f1"] = harmonic(metrics["evidence.precision"], metrics["evidence.recall"])
    else:
        prf(metrics, "evidence", None, None)
    metrics["evidence.sufficient"] = truth(sufficient)
    metrics["fact_claims.exact"] = truth(claimed)
    metrics["status_agreement"] = truth(checks["status"])
    metrics["evidence.admissible"] = truth(checks["citations_admissible"])
    metrics["correct_unknown"] = truth(status == "unknown" and not observed
                                      if expected == "unknown" and status is not None and observed is not None else None)
    refusal = status in ("unknown", "unsupported", "needs_clarification")
    metrics["wrong_refusal"] = truth(refusal if expected == "supported" and status is not None else None)
    metrics["answer_coverage.executed"] = truth(status in ("supported", "partial", "conflicting") if status else None)
    stale_tests = []
    for k, obs in (("stale_source_ids", "source_citations"), ("stale_version_ids", "version_citations")):
        if ref.get(k) is not None:
            stale_tests.append(None if pred.get(obs) is None else bool(set(ref[k]) & set(pred[obs])))
    if ref.get("stale_claims") is not None:
        stale_tests.append(None if observed is None else any(agrees(x, y) for x in ref["stale_claims"] for y in observed))
    stale = True if True in stale_tests else False if stale_tests and None not in stale_tests else None
    metrics["stale_fact_misuse"] = truth(stale)
    if stale_tests:
        checks["no_stale_misuse"] = None if stale is None else not stale
    return checks, sorted(best) if best is not None else None, invalid


def _score_case(ref, pred):
    execution = "NOT_RUN" if pred is None else pred.get("execution", "COMPLETED")
    if execution not in ("COMPLETED", "NOT_RUN", "ERROR"):
        raise ValueError(f"invalid_execution_status:{execution}")
    pred = pred or {}
    metrics = {}
    expected, observed = _status(ref["expected_status"]), _status(pred.get("status"))
    capability = pred.get("capability", ref.get("capability"))
    mode = ref.get("time_mode")
    checks, best, invalid = {}, None, []
    if execution != "COMPLETED":
        outcome = execution
    else:
        checks, best, invalid = _query(ref, pred, metrics)
        checks.update(store_checks(ref, pred, metrics))
        path = path_checks(ref, pred, metrics)
        if ref.get("graph") is not None:
            checks["paths"] = path
        # A known failure is conclusive even when another dimension is unlabelled.
        outcome = "FAIL" if False in checks.values() else None if None in checks.values() else "PASS"
    if mode:
        # Query correctness is distinct from measured storage damage. Preserve
        # explicit missingness when annotations do not determine query correctness.
        dimensions = [v for k, v in checks.items() if k not in ("storage", "history", "sources", "observed_facts")]
        verdict = all(dimensions) if dimensions and None not in dimensions else None
        metrics[f"query_accuracy.{mode}"] = truth(verdict)
    metrics["answer_coverage.assigned"] = truth(execution == "COMPLETED" and observed in ("supported", "partial", "conflicting"))
    metrics["technical_failure.attempted"] = truth(execution == "ERROR" if execution != "NOT_RUN" else None)
    metrics["not_run.assigned"] = truth(execution == "NOT_RUN")
    return {"case_id": ref["case_id"], "capability": capability, "execution": execution, "outcome": outcome,
            "scoring_status": "SCORED" if outcome in ("PASS", "FAIL") else "NOT_SCORED",
            "expected_status": expected, "evidence_reference_scope": ref.get("evidence_reference_scope", "partial"),
            "observed_status": observed, "time_mode": mode, "checks": checks,
            "missing_checks": [k for k, v in checks.items() if v is None], "metrics": metrics,
            "best_source_group": best, "inadmissible_source_ids": invalid}


def score_suite(references, predictions, *, system="unspecified", audit=None):
    """Score independent references and separately observed predictions, including missing assignments.

    Missing facts/observations are represented by absent keys or None. Empty lists
    and maps are observations of emptiness. See WAVE4_SCORER.md for the protocol.
    """
    refs, predictions = _index(references), _index(predictions)
    extra = set(predictions) - set(refs)
    if extra:
        raise ValueError(f"predictions_without_assignment:{sorted(extra)}")
    rows = [_score_case(ref, predictions.get(k)) for k, ref in refs.items()]
    numerators, denominators = Counter(), Counter()
    for row in rows:
        for key, value in row["metrics"].items():
            numerators[key] += value["numerator"]
            denominators[key] += value["denominator"]
    executions = Counter(row["execution"] for row in rows)
    outcomes = Counter(row["outcome"] for row in rows)
    metrics = {key: ratio(numerators[key], den) for key, den in sorted(denominators.items())}
    for key in ("status_agreement", "fact_fields", "fact_claims.exact", "storage.post_state_correct",
                "storage.actual_damage", "history.completeness", "sources.completeness", "correct_unknown",
                "wrong_refusal", "answer_coverage.assigned", "answer_coverage.executed", "stale_fact_misuse",
                "technical_failure.attempted", "not_run.assigned", "path.connected", "path.legal",
                "path.sufficient", "evidence.sufficient", "evidence.admissible",
                *(f"{prefix}.{measure}" for prefix in ("value", "evidence") for measure in ("precision", "recall", "f1"))):
        metrics.setdefault(key, ratio())
    for key in ("current", "strict_history", "bitemporal"):
        metrics.setdefault(f"query_accuracy.{key}", ratio())
    metrics["evidence.f1"] = harmonic(metrics["evidence.precision"], metrics["evidence.recall"])
    return EvaluationReport(
        protocol="next-independent-scoring-v1", system=system, assigned=len(rows),
        execution_counts={k: executions[k] for k in ("COMPLETED", "ERROR", "NOT_RUN")},
        outcome_counts={k: outcomes[k] for k in ("PASS", "FAIL", "ERROR", "NOT_RUN")},
        capability_counts=dict(Counter(r["capability"] for r in rows if r["capability"] is not None)),
        unlabelled_capabilities=sum(r["capability"] is None for r in rows),
        status_counts=dict(Counter(r["observed_status"] for r in rows if r["execution"] == "COMPLETED" and r["observed_status"])),
        unscored_completed=outcomes[None], rows=rows, metrics=metrics,
        resources=resource_usage([p for p in predictions.values() if p.get("execution") != "NOT_RUN"], audit),
    ).model_dump(mode="json")
