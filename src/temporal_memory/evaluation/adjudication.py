"""Record explicit user ratification, then rescore saved dev predictions offline.

AI recommendations, user adoption, metric approvals and formal experiments are
separate records. No provider, write pipeline, or database is used here.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.evaluation.data import ArchiveDataset, strict_loads


ADJUDICATION = "experiments/annotations/dev_adjudication_v1.json"
REVIEWS = "experiments/annotations/dev_review_v2.json"
RESULTS = "experiments/reports/phase5_ratified_dev_v1.json"
AI_REPORT = "experiments/reports/phase5_ai_review_v1.json"
SCOPES = ["answer_accuracy", "refusal", "visible_source_legality"]


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _read(path):
    raw = Path(path).read_bytes()
    return strict_loads(raw), sha256(raw).hexdigest()


def ratify_report(root, *, authorization_text, reviewer, review_date):
    """Call only after the user explicitly adopts the complete AI report."""
    from temporal_memory.review.data import ReviewRepository

    root = Path(root).resolve()
    if not authorization_text.strip() or not reviewer.strip():
        raise ValueError("explicit user authorization and reviewer are required")
    date.fromisoformat(review_date)
    targets = (root / ADJUDICATION, root / REVIEWS)
    if any(p.exists() for p in targets):
        raise FileExistsError("ratification already exists; create a new version instead of overwriting")
    repository = ReviewRepository(root)
    envelope = repository.approval()
    if not envelope["source_matches"]:
        raise ValueError("AI report source changed before ratification")
    report = envelope["report"]
    decisions = [{"item_id": i["id"], "kind": i["kind"], "unit_id": i["unit_id"],
                  "user_decision": i["ai_decision"], "adopted_from_ai": True,
                  "reason": i["ai_reason"], "suggested_change": i["suggested_change"],
                  "track_a_answer_eligible": i["kind"] == "query" and i["ai_decision"] == "pass"
                                             and i["recommend_track_a"] is True}
                 for i in report["items"]]
    approved = sorted(i["unit_id"] for i in decisions if i["track_a_answer_eligible"])
    adjudication = {
        "format": "temporalmemory-user-ratification-v1", "status": "user_adopted_ai_recommendations",
        "archive_sha256": report["archive_sha256"], "ai_report_sha256": envelope["report_sha256"],
        "reviewer": reviewer, "review_date": review_date, "authorization_text": authorization_text,
        "review_method": "explicit_conversation_adoption_of_ai_report",
        "independent_human_review": False, "blind_review": False,
        "approved_metric_scopes": SCOPES, "approved_query_ids": approved,
        "counts": report["counts"], "decisions": decisions,
        "native_action_scoring_approved": False, "full_state_metrics_approved": False,
        "alternative_evidence_sets_approved": False, "formal_experiment_approved": False,
        "paid_batch_approved": False, "core_algorithm_change_approved": False,
        "note": "Adopts pass/revise/defer as recorded; it does not turn all 81 recommendations into pass.",
    }
    adjudication_bytes = _bytes(adjudication)
    original, original_sha = _read(root / "experiments/annotations/dev_review_v1.json")
    reviews = deepcopy(original)
    reviews.update(protocol_version="phase5-user-ratified-answer-scope-v2", review_status="user_ratified_scoped_dev",
                   review_date=review_date, approved_metric_scopes=SCOPES,
                   adjudication_sha256=sha256(adjudication_bytes).hexdigest(),
                   source_review_v1_sha256=original_sha, ai_report_sha256=envelope["report_sha256"],
                   independent_human_review=False, formal_experiment=False,
                   evidence_metrics_approved=False, native_action_scoring_approved=False)
    indexed = {i["unit_id"]: i for i in decisions if i["kind"] == "query"}
    for query in reviews["queries"]:
        decision = indexed[query["query_id"]]
        query.update(previous_proposed_track_a_eligible=query["proposed_track_a_eligible"],
                     proposed_track_a_eligible=decision["track_a_answer_eligible"],
                     track_a_eligible=decision["track_a_answer_eligible"],
                     review_status={"pass": "approved", "revise": "revision_required", "defer": "deferred"}[decision["user_decision"]],
                     reviewer=reviewer, review_date=review_date, reason=decision["reason"],
                     approved_metric_scopes=SCOPES if decision["track_a_answer_eligible"] else [],
                     user_decision=decision["user_decision"])
        if decision["user_decision"] == "revise":
            query["support_status"] = "INCOMPATIBLE_PROTOCOL"
    for target, raw in zip(targets, (adjudication_bytes, _bytes(reviews))):
        with target.open("xb") as stream:
            stream.write(raw)
    return load_ratification(root, report, envelope["report_sha256"])


def load_ratification(root, ai_report, ai_report_sha256):
    """Read-only attachment to the original AI report, also usable by its UI."""
    root = Path(root)
    if not (root / ADJUDICATION).is_file():
        return None
    adjudication, adjudication_sha = _read(root / ADJUDICATION)
    reviews, reviews_sha = _read(root / REVIEWS)
    if (adjudication["ai_report_sha256"] != ai_report_sha256
            or adjudication["archive_sha256"] != ai_report["archive_sha256"]
            or reviews["adjudication_sha256"] != adjudication_sha
            or reviews["archive_sha256"] != ai_report["archive_sha256"]
            or reviews["approved_metric_scopes"] != SCOPES or adjudication["approved_metric_scopes"] != SCOPES
            or any(adjudication[flag] is not False for flag in ("formal_experiment_approved", "paid_batch_approved",
                   "native_action_scoring_approved", "full_state_metrics_approved", "alternative_evidence_sets_approved",
                   "core_algorithm_change_approved", "independent_human_review", "blind_review"))
            or not all(adjudication.get(key) for key in ("reviewer", "review_date", "authorization_text"))):
        raise ValueError("ratification source or authority mismatch")
    expected = {i["id"]: i for i in ai_report["items"]}
    decisions = adjudication["decisions"]
    if len(decisions) != len(expected) or {i["item_id"] for i in decisions} != expected.keys():
        raise ValueError("ratification must account for all AI review units")
    for decision in decisions:
        item = expected[decision["item_id"]]
        should_approve = item["kind"] == "query" and item["ai_decision"] == "pass" and item["recommend_track_a"] is True
        if (decision["user_decision"] != item["ai_decision"] or decision["unit_id"] != item["unit_id"]
                or decision["track_a_answer_eligible"] is not should_approve or decision["adopted_from_ai"] is not True):
            raise ValueError("ratification differs from explicit all-AI adoption")
    approved = {i["unit_id"] for i in ai_report["items"] if i["kind"] == "query"
                and i["ai_decision"] == "pass" and i["recommend_track_a"] is True}
    if (set(adjudication["approved_query_ids"]) != approved
            or {q["query_id"] for q in reviews["queries"] if q["track_a_eligible"]} != approved):
        raise ValueError("ratification broadens the approved query set")
    for query in reviews["queries"]:
        decision = expected["query:" + query["query_id"]]["ai_decision"]
        if query["review_status"] != {"pass": "approved", "revise": "revision_required", "defer": "deferred"}[decision]:
            raise ValueError("query review does not match the user's adopted decision")
    result = None
    if (root / RESULTS).is_file():
        result, _ = _read(root / RESULTS)
        if result["adjudication_sha256"] != adjudication_sha or result["query_reviews_sha256"] != reviews_sha:
            raise ValueError("retrospective result belongs to another ratification")
    return {"adjudication": adjudication, "adjudication_sha256": adjudication_sha,
            "query_reviews_sha256": reviews_sha, "approved_query_count": len(approved),
            "adopted_unit_count": len(decisions), "retrospective_results": result}


def rescore_saved_runs(root):
    """Produce a new retrospective report; do not overwrite saved run scores."""
    from temporal_memory.evaluation.runner import QueryPrediction
    from temporal_memory.evaluation.scoring import answer_scope_metrics, score_queries
    from temporal_memory.review.data import ReviewRepository, VARIANTS

    root = Path(root).resolve()
    if (root / RESULTS).exists():
        raise FileExistsError("retrospective result already exists")
    repository = ReviewRepository(root)
    ai_report, ai_sha = _read(root / AI_REPORT)
    adopted = load_ratification(root, ai_report, ai_sha)
    if adopted is None:
        raise ValueError("explicit user ratification is required before rescoring")
    reviews, _ = _read(root / REVIEWS)
    dataset = ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip")
    runs = {}
    for run_id in repository.run_ids():
        path, config, metadata, _ = repository._run(run_id)
        overview = repository.overview(run_id)
        if any(not item["matches"] for item in overview["integrity"]):
            raise ValueError("saved artifacts differ from published pilot locks")
        variants, pinned = {}, {}
        for filename in ("configuration.json", "run.json"):
            pinned[filename] = sha256((path / filename).read_bytes()).hexdigest()
        for variant in VARIANTS:
            raw = (path / f"{variant}.jsonl").read_bytes()
            pinned[f"{variant}.jsonl"] = sha256(raw).hexdigest()
            predictions = tuple(QueryPrediction.model_validate_json(line) for line in raw.splitlines() if line.strip())
            score = score_queries(dataset, "dev", predictions, reviews=reviews)
            approved = [r for r in score["details"] if r["track_a_eligible"]]
            selected = [r for r in score["details"] if r["scenario_id"] in metadata["completed_scenarios"]]
            by_type = defaultdict(list)
            for row in approved:
                by_type[row["query_type"]].append(row)
            variants[variant] = {
                "approved_answer_metrics": score["track_a_metrics"],
                "approved_by_query_type": {key: answer_scope_metrics(rows) for key, rows in by_type.items()},
                "approved_details": [{k: r[k] for k in ("query_id", "query_type", "status", "correct", "gold_unknown", "refused")} for r in approved],
                "all_selected_diagnostics": answer_scope_metrics(selected),
                "full_dev": {"queries": score["full_query_count"], "submitted": score["submitted_predictions"],
                             "missing": sum(r["status"] == "missing" for r in score["details"]),
                             "capability_counts": score["coverage_counts"], "capability_coverage": score["capability_coverage"]},
            }
        if any(sha256((path / name).read_bytes()).hexdigest() != value for name, value in pinned.items()):
            raise ValueError("run artifacts changed during retrospective scoring")
        runs[run_id] = {"execution_mode": config["execution_mode"], "actual_calls_in_original_run": metadata["actual_calls"],
                        "input_sha256": pinned, "variants": variants}
    result = {
        "format": "temporalmemory-ratified-dev-results-v1", "archive_sha256": dataset.sha256,
        "adjudication_sha256": adopted["adjudication_sha256"], "query_reviews_sha256": adopted["query_reviews_sha256"],
        "approved_query_count": adopted["approved_query_count"], "approved_metric_scopes": SCOPES,
        "formal_experiment": False, "evaluation_mode": "retrospective_user_ratified_dev",
        "additional_model_calls": 0, "native_action_macro_f1": None, "full_state_metrics": None,
        "alternative_evidence_set_metrics": None,
        "scoring_source_sha256": {name: sha256((root / name).read_bytes()).hexdigest() for name in (
            "src/temporal_memory/evaluation/scoring.py", "src/temporal_memory/evaluation/adjudication.py")},
        "runs": runs,
        "limitations": ["AI review and user ratification occurred after observing dev predictions; this is not a prospective formal experiment.",
                        "19 approved answers do not establish generalization, independent annotation, or full S1-S7 capability.",
                        "B2, Ours and time ablation share writes; equal update decisions do not measure graph contribution.",
                        "Native action, full state and alternative evidence sets remain unapproved; no paid batch is authorized."],
    }
    with (root / RESULTS).open("xb") as stream:
        stream.write(_bytes(result))
    return result
