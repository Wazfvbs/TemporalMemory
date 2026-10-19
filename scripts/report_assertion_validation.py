"""Freeze a completed assertion validation, then independently audit and score it.

No model APIs. V3 answers stay in their original scope. Assertion-history and
self-report diagnostics are not substituted into B0/B2/Ours predictions.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from report_phase5_regression import audit_predictions, evaluate, frozen_run
from temporal_memory.contracts import IngestRequest, MemoryFact, PolicyConfig
from temporal_memory.evaluation.assertion_validation import validation_config, assertion_view
from temporal_memory.evaluation.reliable import extraction_verdict
from temporal_memory.evaluation.reliable_regression import load_protocol
from temporal_memory.evaluation.runner import CallObservation, QueryPrediction
from temporal_memory.evaluation.scoring import answer_matches, percentile, summarize_calls
from temporal_memory.memory.compatibility import CompatibilityPolicy
from temporal_memory.memory.retention import RetentionPolicy
from temporal_memory.providers.config import RuntimeSettings
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def replay_new_policy(contexts, stored_events):
    if contexts["status"] != "frozen_actual_inputs":
        raise ValueError("write contexts could not be reconstructed")
    result = []
    for context in contexts["contexts"]:
        request = IngestRequest.model_validate_json(json.dumps(context["request"]))
        candidates = tuple(MemoryFact.model_validate_json(json.dumps(f)) for f in context["candidates"])
        policy = PolicyConfig.model_validate_json(json.dumps(context["policy_config"]))
        if policy.version not in {"assertion-compatible-v2", "assertion-retention-v3"}:
            raise ValueError("unrecognized new write-policy version")
        policy_type = RetentionPolicy if policy.version == "assertion-retention-v3" else CompatibilityPolicy
        replay = policy_type(policy).decide(request, candidates)
        actual = stored_events[request.request_id]
        if (replay.action.value != context["stored_action"] or replay.action.value != actual["action"]
                or set(replay.affected_fact_ids) != set(actual["affected_fact_ids"]) or replay.reason != actual["reason"]):
            raise ValueError("new policy replay disagrees with persisted decision")
        result.append({"request_id": request.request_id, "event_id": context["event_id"],
            "candidate": request.candidate.model_dump(mode="json"),
            "analysis": request.analysis.model_dump(mode="json"),
            "candidates": context["candidates"], "policy_config": context["policy_config"],
            "stored_action": context["stored_action"], "new_policy_replay_action": replay.action.value,
            "stored_affected_fact_ids": actual["affected_fact_ids"],
            "replayed_affected_fact_ids": list(replay.affected_fact_ids),
            "legacy_policy_replay_action": context["declared_policy_replay_action"], "consistent": True})
    protocol = "v3" if any(c["policy_config"]["version"] == "assertion-retention-v3" for c in contexts["contexts"]) else "v2"
    return {"status": "frozen_assertion_" + protocol + "_actual_inputs", "checked": len(result), "consistent": len(result),
            "contexts": result, "note": "Conditional execution agreement does not establish semantic correctness."}


def raw_extraction(trace, references):
    assertions = trace["assertions"]
    consumed, result = set(), []
    for reference in references:
        candidate = next((a for a in assertions if a["assertion_id"] not in consumed
            and trace["source_map"][a["episode_id"]] == reference["event_id"]
            and all(a["memory"][k] == reference[k] for k in ("subject", "predicate", "object"))), None)
        if candidate is None:
            result.append({"reference_id": reference["reference_id"], "event_id": reference["event_id"],
                           "status": "missing_validated_assertion"})
            continue
        consumed.add(candidate["assertion_id"])
        raw = dict(candidate["memory"])
        scope = candidate["condition_scope"]
        raw["condition_spec"] = {"kind": "known" if scope == "conditional" else scope,
                                 "text": raw["condition"] if scope == "conditional" else None}
        verdict = extraction_verdict(reference, raw, source_event_id=reference["event_id"],
            recorded_at=reference["record_time"], uncertain=candidate["model_uncertain"])
        result.append({"reference_id": reference["reference_id"], "event_id": reference["event_id"],
                       "status": "observed", "assertion_id": candidate["assertion_id"], **verdict})
    return {"reference_units": len(result), "matched_validated_assertions": len(consumed),
            "missing": sum(d["status"] != "observed" for d in result),
            "modality_family_errors": sum(d.get("fields", {}).get("modality") is False for d in result),
            "raw_modality_subtype_errors": sum(d.get("fields", {}).get("raw_modality") is False for d in result),
            "details": result, "note": "Source-validated assertion projection over the existing reference subset, not all events. Failed raw replies and uncovered transitions are reported separately. No gold is supplied to inference."}


def audit_assertion_views(run, config, traces, cases, expected):
    runtime = RuntimeSettings.model_validate_json(json.dumps(config["runtime"]))
    result, probes = [], []
    for sid, trace in traces.items():
        user = "actor_" + sha256(sid.encode()).hexdigest()[:16]
        with AssertionStore(run / sid / "versioned.sqlite3", read_only=True) as store:
            for saved in trace["assertion_views"]:
                case = cases[saved["query_id"]]
                actual = assertion_view(store, user, case, runtime)
                if actual != saved:
                    raise ValueError("assertion view does not match independently recomputed source state")
                item = dict(actual, persisted_replay_verified=True)
                if "answer" in saved:
                    answer = saved["answer"]
                    kind = "SCALAR" if answer["status"] == "supported" else "UNKNOWN"
                    pred = QueryPrediction(query_id=case.query_id, status="ok", answer_kind=kind, value=answer["value"], elapsed_ms=0.0)
                    item["original_answer_diagnostic_correct"] = answer_matches(expected[case.query_id], pred)
                result.append(item)
            # Public assertion slots at their own arrival times, not gold queries.
            history = AssertionHistory(store, single_valued_predicates=runtime.policy.single_valued_predicates)
            for record in store.assertions(user):
                fact = record.memory
                if fact.predicate not in runtime.policy.single_valued_predicates:
                    continue
                answer = history.latest_observation(user, fact.subject, fact.predicate, known_at=record.known_at)
                probes.append({"event_id": trace["source_map"][record.episode_id], "assertion_id": record.assertion_id,
                    "known_at": record.known_at.isoformat(), "answer": answer.model_dump(mode="json"),
                    "purpose": "current self-report capability; not an added approved evaluation query"})
    return {"separate_from_baseline_predictions": True, "query_views": result, "latest_self_report_probes": probes}


def report(run, output):
    run, output = Path(run).resolve(), Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT / "runs"):
        raise ValueError("scoring output must be a new directory under runs")
    config, metadata, predictions, traces, execution_lock = frozen_run(run)
    validation_config(json.dumps(config["pilot"]))
    if metadata["terminal_error"] is not None:
        raise ValueError("cannot treat an incomplete run as a complete comparison")
    historical = json.loads((run / "historical-inputs.json").read_bytes())
    if any(digest(ROOT / name) != value for name, value in historical.items()):
        raise ValueError("historical input changed")
    if any(digest(ROOT / name) != value for name, value in config["code_sha256"].items()):
        raise ValueError("execution source changed before independent scoring")
    output.mkdir(parents=True)
    write(output / "execution-before-oracle.json", execution_lock)
    # Oracle access begins here, after all predictions/database bytes are locked.
    protocol, rows, cases = load_protocol(ROOT)
    expected = {q["query_id"]: q["expected"] for row in rows.values() for cp in row["checkpoints"] for q in cp["queries"]}
    audit = audit_predictions(run, config, predictions, traces, cases)
    current = evaluate(run, config, predictions, traces, protocol, rows, cases)
    current["conditional_policy_execution"] = {sid: replay_new_policy(context,
        {w["request"]["request_id"]: w["outcome"]["event"] for w in traces[sid]["writes"] if "request" in w})
        for sid, context in current["conditional_policy_execution"].items()}
    current["raw_validated_assertion_extraction"] = {sid: raw_extraction(trace, [r for r in protocol["fact_references"] if r["event_id"].startswith(sid + "-")]) for sid, trace in traces.items()}
    views = audit_assertion_views(run, config, traces, cases, expected)
    observations = tuple(CallObservation.model_validate_json(json.dumps(c)) for c in metadata["calls"])
    calls = summarize_calls((QueryPrediction(query_id="ledger", status="not_supported", elapsed_ms=0.0, calls=observations),))
    calls["by_task"] = {task: {"count": sum(c.task == task for c in observations),
        "status": dict(Counter(c.status for c in observations if c.task == task)),
        "known_total_tokens": sum(c.total_tokens or 0 for c in observations if c.task == task),
        "p50_ms": percentile([c.latency_ms for c in observations if c.task == task], .5),
        "p95_ms": percentile([c.latency_ms for c in observations if c.task == task], .95)} for task in sorted({c.task for c in observations})}
    calls["wall_seconds"] = (datetime.fromisoformat(metadata["finished_at"]) - datetime.fromisoformat(config["started_at"])).total_seconds()
    attempts = [a for trace in traces.values() for a in trace["model_attempts"]]
    failures = [{"event_id": e["event_id"], "error_code": e["error_code"],
        "source_retained_B0": e["source_retained_B0"], "source_retained_versioned": e["source_retained_versioned"],
        "attempts": e["attempts"]} for trace in traces.values() for e in trace["events"] if e["status"] == "failed"]
    layered = config["runtime"]["memory_protocol"] == "assertion-v3"
    previous = json.loads((ROOT / "experiments/reports" / ("phase5_assertion_live_validation_v1.json" if layered else "phase5_live_regression_v1.json")).read_bytes())
    result = {"version": "phase5-layered-live-validation-v1" if layered else "phase5-assertion-live-validation-v1", "formal_experiment": False,
        "authorization": config["pilot"], "runtime": config["runtime"],
        "scope": list(traces), "events": sum(len(t["events"]) for t in traces.values()), "queries_per_variant": 15,
        "approved_selected_count": 11, "approved_global_count": 19, "full_dev_count": 304,
        "source_retention": {"B0": sum(e["source_retained_B0"] for t in traces.values() for e in t["events"]),
            "versioned": sum(e["source_retained_versioned"] for t in traces.values() for e in t["events"])},
        "validated_assertions": sum(len(t["assertions"]) for t in traces.values()),
        "validated_assertion_records": {sid: trace["assertions"] for sid, trace in traces.items()},
        "model_attempt_statuses": dict(Counter(a["trace"]["status"] for a in attempts)),
        "events_failed": failures, "calls": calls, "persisted_evidence_audit": audit,
        "current": current, "assertion_view_diagnostics": views,
        "previous_single_run_same_11_queries": {v: data["approved_selected_11"] for v, data in previous["current"]["variants"].items()},
        "execution_sha256_before_oracle_access": execution_lock, "historical_input_sha256": historical,
        "historical_files_verified": len(historical),
        "comparison_limits": ["Development diagnostics only; the 19-query scope and gold are unchanged.",
            "B2/Ours share writes and the same model extraction; matching updates are not a graph contribution.",
            "Assertion views and self-report probes do not replace any baseline or V3 prediction.",
            "Current model prompts/schema/policy differ from historical runs; this is not a causal prompt or graph experiment.",
            "Wire failures, domain validation failures, IGNORE, CONFIRM and semantic UNKNOWN are reported separately.",
            "Price and bill unavailable; measured token usage is not an actual monetary cost.",
            "One authorized run is complete; unused request allowance is not reused for tuning."]}
    if layered:
        result["layered_diagnostics"] = {
            "event_extraction_status": dict(Counter(e["extraction_status"] for t in traces.values() for e in t["events"])),
            "quarantined_items": [{"event_id": e["event_id"], "items": e["quarantined_items"]}
                for t in traces.values() for e in t["events"] if e["quarantined_items"]],
            "assertion_validation_issues": [{"event_id": t["source_map"][a["episode_id"]],
                "assertion_id": a["assertion_id"], "issues": a["validation_issues"]} for t in traces.values() for a in t["assertions"] if a["validation_issues"]],
            "observation_origins": dict(Counter(a["observation_origin"] for t in traces.values() for a in t["assertions"])),
            "transition_origins": dict(Counter(a["transition_origin"] for t in traces.values() for a in t["assertions"])),
            "resolutions": [{"event_id": t["source_map"][a["episode_id"]], "assertion_id": a["assertion_id"],
                "fields": a["resolutions"]} for t in traces.values() for a in t["assertions"] if a["resolutions"]],
            "note": "Canonical entity IDs are resolved by the frozen ingestion contract; raw_memory is retained. No model modality or gold is rewritten."}
    sources = [Path(__file__), ROOT / "scripts/report_phase5_regression.py", *ROOT.glob("src/temporal_memory/**/*.py")]
    write(output / "scoring-sources.json", {p.relative_to(ROOT).as_posix(): digest(p) for p in sources})
    with ZipFile(output / "scoring-sources.zip", "w", ZIP_DEFLATED) as archive:
        for path in sources:
            archive.write(path, path.relative_to(ROOT).as_posix())
    if any(digest(run / name) != value for name, value in execution_lock.items()):
        raise ValueError("execution artifacts changed during scoring")
    write(output / "report.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.run, args.output)
    print(json.dumps({"actual_calls": result["calls"]["actual_calls"], "historical_files_verified": result["historical_files_verified"],
        "approved_11": {v: data["approved_selected_11"] for v, data in result["current"]["variants"].items()}}, ensure_ascii=False))
