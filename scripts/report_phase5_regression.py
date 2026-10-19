"""Independently audit and score a completed repair run; never call a model."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from temporal_memory.contracts import MemoryFact
from temporal_memory.evaluation.data import ArchiveDataset, strict_loads
from temporal_memory.evaluation.experiment import EvidenceRecord, VARIANTS, compose, records_at
from temporal_memory.evaluation.pilot import RepairRegressionConfig
from temporal_memory.evaluation.protocol import parse_query
from temporal_memory.evaluation.reliable import query_summary, score_query_v3
from temporal_memory.evaluation.reliable_regression import (
    digest, freeze_policy_contexts, load_protocol, score_extraction, score_states, write_new,
)
from temporal_memory.evaluation.runner import CallObservation, QueryPrediction
from temporal_memory.evaluation.scoring import answer_matches, fraction, percentile, summarize_calls
from temporal_memory.evaluation.state_scoring import audit_retrieval
from temporal_memory.evaluation.unknown import audit_unknown_explanation
from temporal_memory.storage import SQLiteStore

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ("TM-S1-001", "TM-S2-001", "TM-S6-001")


def read(path):
    return strict_loads(Path(path).read_bytes())


def frozen_run(run):
    """Read/hash every execution artifact before oracle access; never rewrite it."""
    config, meta = read(run / "configuration.json"), read(run / "run.json")
    if tuple(meta["completed_scenarios"]) != SCOPE or tuple(config["pilot"]["scenario_ids"]) != SCOPE:
        raise ValueError("only the complete authorized three-scene run can be scored here")
    predictions = {v: tuple(QueryPrediction.model_validate_json(line)
        for line in (run / f"{v}.jsonl").read_bytes().splitlines() if line.strip()) for v in VARIANTS}
    for records in predictions.values():
        if len(records) != 15 or len({p.query_id for p in records}) != 15:
            raise ValueError("keep all 15 selected queries, including failed/unsupported predictions")
    traces = {sid: read(run / sid / "trace.json") for sid in SCOPE}
    lock = {p.relative_to(run).as_posix(): digest(p) for p in run.rglob("*") if p.is_file()}
    return config, meta, predictions, traces, lock


def audit_predictions(run, config, predictions, traces, cases):
    result = {}
    for variant in VARIANTS:
        indexed = {p.query_id: p for p in predictions[variant]}
        paths, explanations, checked = [], 0, 0
        for sid, trace in traces.items():
            database = run / sid / ("append.sqlite3" if variant == "B0" else "versioned.sqlite3")
            with SQLiteStore(database, read_only=True) as store:
                for observed in trace["retrieval"][variant]:
                    case = cases[observed["query_id"]]
                    prediction = indexed[case.query_id]
                    if case.scenario_id != sid:
                        raise ValueError("retrieval belongs to another scenario")
                    paths.extend(audit_retrieval(observed, case, store,
                        fact_budget=config["pilot"]["fact_budget"], context_chars=config["pilot"]["context_chars"]))
                    query, source_map = case.model_input()
                    if not set(prediction.evidence_event_ids) <= set(source_map.values()):
                        raise ValueError("prediction cites future or foreign evidence")
                    selected = tuple(EvidenceRecord(MemoryFact.model_validate_json(json.dumps(r["fact"])),
                        tuple(r["event_ids"]), r["revision"]) for r in observed["selected"])
                    if prediction.status == "ok":
                        kind, value, ids, _ = compose(query, parse_query(query), selected, variant)
                        if prediction.answer_kind != kind or prediction.value != value:
                            raise ValueError("answer disagrees with independently recomposed persisted evidence")
                        if kind != "UNKNOWN" and set(prediction.evidence_event_ids) != {source_map[e] for e in ids}:
                            raise ValueError("answer citations differ from persisted composition")
                    if "unknown_explanation" in observed:
                        user = "actor_" + sha256(sid.encode()).hexdigest()[:16]
                        actual = audit_unknown_explanation(observed["unknown_explanation"], query, parse_query(query),
                            store, user, all_records=records_at(store, user, query), selected=selected,
                            fact_budget=config["pilot"]["fact_budget"], context_chars=config["pilot"]["context_chars"])
                        if (prediction.status != "ok" or prediction.answer_kind != "UNKNOWN"
                                or prediction.explanation != actual["message"]
                                or prediction.uncertainty_reason != actual["category"]
                                or set(prediction.evidence_event_ids) != {source_map[e] for e in actual["event_ids"]}):
                            raise ValueError("prediction disagrees with persisted UNKNOWN explanation")
                        explanations += 1
                    elif prediction.explanation is not None:
                        raise ValueError("prediction explanation has no persisted trace")
                    checked += 1
        result[variant] = {"checked_queries": checked, "unknown_explanations_recomputed": explanations,
            "returned_paths": len(paths), "path_time_states": dict(Counter(p["temporal_state"] for p in paths)),
            "persisted_revision_provenance_budget_and_known_time": "passed"}
    return result


def evaluate(run, config, predictions, traces, protocol, rows, cases):
    approved = set(protocol["approval_audit"]["approved_query_ids"])
    selected_ids = {qid for qid, c in cases.items() if c.scenario_id in SCOPE}
    selected_approved = sorted(approved & selected_ids)
    if len(selected_ids) != 15 or len(selected_approved) != 11:
        raise ValueError("approved or selected query scope changed")
    expected = {q["query_id"]: q["expected"] for row in rows.values() for cp in row["checkpoints"] for q in cp["queries"]}
    refs = {r["query_id"]: r for r in protocol["queries"]}
    extraction, policies, states = {}, {}, {}
    for sid, trace in traces.items():
        extraction[sid] = score_extraction(trace, [r for r in protocol["fact_references"] if r["event_id"].startswith(sid + "-")])
        policies[sid] = freeze_policy_contexts(trace, config["code_sha256"], ROOT)
        state_refs = [s for s in protocol["state_units"] if s["scenario_id"] == sid]
        states[sid] = {v: score_states(trace, state_refs, rows[sid], key) for v, key in (("B0", "B0"), ("versioned", "versioned"))}
    variants = {}
    for variant in VARIANTS:
        indexed = {p.query_id: p for p in predictions[variant] if p.query_id in selected_ids}
        if set(indexed) != selected_ids:
            raise ValueError("missing/foreign selected prediction IDs")
        details = [score_query_v3(cases[qid], expected[qid], refs[qid], indexed.get(qid)) for qid in sorted(approved)]
        subset = [d for d in details if d["query_id"] in selected_approved]
        raw = [{"query_id": qid, "status": indexed[qid].status,
                "answer_correct": indexed[qid].status == "ok" and answer_matches(expected[qid], indexed[qid]),
                "prediction": indexed[qid].model_dump(mode="json")} for qid in sorted(selected_ids)]
        variants[variant] = {"approved_selected_11": query_summary(subset), "approved_selected_details": subset,
            "by_scenario": {sid: query_summary([d for d in subset if d["query_id"].startswith(sid + "-")]) for sid in SCOPE},
            "approved_global_19_with_8_outside_scope_missing": query_summary(details),
            "selected_15_original_answer_diagnostic": fraction(sum(r["answer_correct"] for r in raw), len(selected_ids)),
            "selected_15_execution_status": dict(Counter(p.status for p in indexed.values())),
            "selected_15_details": raw,
            "full_dev": {"total": len(cases), "submitted": len(indexed), "missing": len(cases) - len(indexed),
                "answer_accuracy_diagnostic_with_missing": fraction(sum(r["answer_correct"] for r in raw), len(cases)),
                "reviewed_capability_lower_bound": fraction(len(approved), len(cases)),
                "complete_capability_point_estimate": None}}
    return {"variants": variants, "extraction": extraction, "conditional_policy_execution": policies,
            "state_fragments_diagnostic": states,
            "state_limit": "Legacy null condition remains unknown; no full state score or actual destructive-overwrite rate.",
            "shared_versioned_writes_verified": all(len(set(s["write_state_sha256"].values())) == 1
                and next(iter(s["write_state_sha256"].values())) == sha256(json.dumps(s["versioned"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                for t in traces.values() for s in t["states"])}


def report(run, output, input_lock):
    if output.exists():
        raise FileExistsError("use a new scoring output directory")
    config, meta, predictions, traces, execution_lock = frozen_run(run)
    RepairRegressionConfig.model_validate_json(json.dumps(config["pilot"]))
    frozen_inputs = read(input_lock)
    if any(digest(ROOT / path) != h for path, h in frozen_inputs.items()):
        raise ValueError("protected historical inputs changed")
    # Only now may this process read oracle answers and reviewed sidecars.
    protocol, rows, cases = load_protocol(ROOT)
    checks = audit_predictions(run, config, predictions, traces, cases)
    current = evaluate(run, config, predictions, traces, protocol, rows, cases)
    old_run = ROOT / "runs/phase5/live-dev-v2"
    old_config = read(old_run / "configuration.json")
    old_predictions = {v: tuple(QueryPrediction.model_validate_json(line) for line in (old_run / f"{v}.jsonl").read_bytes().splitlines()) for v in VARIANTS}
    old_traces = {sid: read(old_run / sid / "trace.json") for sid in SCOPE}
    historical = evaluate(old_run, old_config, old_predictions, old_traces, protocol, rows, cases)
    observations = tuple(CallObservation.model_validate_json(json.dumps(c)) for c in meta["calls"])
    calls = summarize_calls((QueryPrediction(query_id="actual-call-ledger", status="not_supported", elapsed_ms=0.0, calls=observations),))
    calls["by_task"] = {task: {"attempts": sum(c.task == task for c in observations),
        "status_counts": dict(Counter(c.status for c in observations if c.task == task)),
        "error_codes": dict(Counter(c.error_code for c in observations if c.task == task and c.error_code)),
        "known_total_tokens": sum(c.total_tokens or 0 for c in observations if c.task == task),
        "p50_latency_ms": percentile([c.latency_ms for c in observations if c.task == task], .5),
        "p95_latency_ms": percentile([c.latency_ms for c in observations if c.task == task], .95)} for task in sorted({c.task for c in observations})}
    attempts = {}
    for sid, trace in traces.items():
        for write in trace["writes"]:
            for attempt in write.get("request", {}).get("inference_trace", write.get("attempts", [])):
                key = (write["event_id"], json.dumps(attempt, sort_keys=True))
                attempts[key] = {"scenario_id": sid, "event_id": write["event_id"], **attempt}
    observed_attempts = list(attempts.values())
    calls["execution_status_counts"] = dict(Counter(c.status for c in observations))
    calls["cache_hits_from_wire_observations"] = calls.pop("cache_hits")
    calls["cache_reuse_observation_count"] = len(meta["cache_hits"])
    calls["cache_reuse_observations"] = meta["cache_hits"]
    failures = [{"scenario_id": sid, **w} for sid, t in traces.items() for w in t["writes"] if "request" not in w]
    result = {"version": "phase5-repair-live-regression-report-v1", "protocol_version": protocol["protocol_version"],
        "formal_experiment": False, "scope": list(SCOPE), "events": 12, "queries": 15,
        "global_approved_count": 19, "selected_approved_count": 11,
        "archive_sha256": protocol["archive_sha256"], "v3_protocol_sha256": digest(ROOT / "experiments/annotations/dev_protocol_v3.json"),
        "authorization": config["pilot"], "models": {n: {k: config["runtime"][n][k] for k in ("model_id", "revision")} for n in ("chat", "embedding")},
        "generation": config["runtime"]["generation"], "request_budget": 80, "calls": calls,
        "event_execution_failures": failures, "current": current, "historical_live_v2_same_scope": historical,
        "inference_attempt_diagnostics": {"observed_unique_attempts": len(observed_attempts),
            "statuses": dict(Counter(a["status"] for a in observed_attempts)), "details": observed_attempts,
            "note": "Deduplicated saved inference attempts, not actual HTTP call count. Some failed prepare paths can lack earlier successful extraction attempts; the wire ledger is authoritative for calls/usage."},
        "persisted_evidence_audit": checks, "original_execution_sha256_before_oracle_access": execution_lock,
        "historical_inputs": {"checked_files": len(frozen_inputs), "unchanged": True},
        "comparison_limits": ["Historical max_tokens=2048; this run=4096. Not a controlled causal estimate of Prompt effects.",
            "Same model IDs, but remote revision is not confirmed; cached shared execution is not independent baseline latency.",
            "11 approved development answers here, 19 global approvals unchanged; evidence groups/state fragments are diagnostic, not independently human-reviewed benchmark gold.",
            "B2/Ours/ablation share writes; equal update results are not graph contributions.",
            "Full dev denominator 304 and out-of-scope/missing/unsupported results retained; no algorithm-superiority claim.",
            "No validation/test, no rerun of old Prompt, actual monetary cost unknown."]}
    if any(digest(run / p) != h for p, h in execution_lock.items()) or any(digest(ROOT / p) != h for p, h in frozen_inputs.items()):
        raise ValueError("execution or historical files changed during scoring")
    sources = list((ROOT / "src/temporal_memory").rglob("*.py")) + [Path(__file__).resolve()]
    write_new(output / "scoring_configuration.json", {"source_sha256": {p.relative_to(ROOT).as_posix(): digest(p) for p in sources}})
    with ZipFile(output / "scoring_source_snapshot.zip", "x", compression=ZIP_DEFLATED) as snapshot:
        for source in sources:
            snapshot.write(source, source.relative_to(ROOT).as_posix())
    write_new(output / "report.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input-lock", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.run.resolve(), args.output.resolve(), args.input_lock)
    print(json.dumps({"report": str(args.output / "report.json"), "actual_calls": result["calls"]["actual_calls"],
        "approved_selected_11": {v: r["approved_selected_11"]["answer_accuracy"] for v, r in result["current"]["variants"].items()}}, ensure_ascii=False))
