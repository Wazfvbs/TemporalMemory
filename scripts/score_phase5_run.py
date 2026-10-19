"""Separate oracle-side scorer for a stateful dev run; no model calls."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path

from temporal_memory.evaluation.data import ArchiveDataset, strict_loads
from temporal_memory.evaluation.experiment import VARIANTS, EvidenceRecord, records_at
from temporal_memory.evaluation.unknown import audit_unknown_explanation
from temporal_memory.evaluation.protocol import parse_query
from temporal_memory.contracts import MemoryFact
from temporal_memory.evaluation.pilot import write_json
from temporal_memory.evaluation.runner import QueryPrediction
from temporal_memory.evaluation.scoring import _aggregate, fraction, percentile, score_queries, summarize_calls
from temporal_memory.evaluation.state_scoring import audit_retrieval, native_actions, protected_states, source_retention
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.storage import SQLiteStore

ROOT = Path(__file__).resolve().parents[1]


def score_run(run):
    run = Path(run)
    dataset = ArchiveDataset(ROOT / "data/TemporalMemory-Eval-v0.1.0.zip")
    frozen = strict_loads((run / "configuration.json").read_bytes())
    metadata = strict_loads((run / "run.json").read_bytes())
    if frozen["pilot"]["archive_sha256"] != dataset.sha256 or frozen["pilot"]["split"] != "dev":
        raise ValueError("source/split mismatch")
    paths = {name: ROOT / "experiments/annotations" / name for name in ("dev_review_v1.json", "dev_native_units_v1.json", "dev_state_units_v1.json")}
    annotations = {name: strict_loads(path.read_bytes()) for name, path in paths.items()}
    if any(a["archive_sha256"] != dataset.sha256 for a in annotations.values()):
        raise ValueError("annotation source mismatch")
    reviews = annotations["dev_review_v1.json"]
    scoring_sources = list((ROOT / "src/temporal_memory").rglob("*.py")) + [Path(__file__).resolve()]
    scoring_provenance = {"version":"phase5-dev-score-v2",
        "source_sha256":{p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest() for p in scoring_sources},
        "annotation_sha256":{name:sha256(path.read_bytes()).hexdigest() for name,path in paths.items()}}
    with ZipFile(run / "scoring_source_snapshot.zip", "w", compression=ZIP_DEFLATED) as snapshot:
        for path in scoring_sources:
            snapshot.write(path,path.relative_to(ROOT).as_posix())
    write_json(run / "scoring_configuration.json",scoring_provenance)
    traces = [strict_loads((run / sid / "trace.json").read_bytes()) for sid in metadata["completed_scenarios"]]
    selected = set(metadata["completed_scenarios"])
    blind = {r["scenario_id"]: r for r in dataset.rows("blind", "dev")}
    reports = {}
    for variant in VARIANTS:
        predictions = tuple(QueryPrediction.model_validate_json(line) for line in (run / f"{variant}.jsonl").read_text(encoding="utf-8").splitlines())
        full = score_queries(dataset, "dev", predictions, reviews=reviews)
        details = [d for d in full["details"] if d["scenario_id"] in selected]
        proposed = {q["query_id"] for q in reviews["queries"] if q["proposed_track_a_eligible"]}
        metrics = _aggregate(details)
        graph_details = [d for d in details if d["query_type"] == "GRAPH_MULTI_HOP"]
        paths_returned = []
        for t in traces:
            cases = {c.query_id: c for c in requests_from_scenario(blind[t["scenario_id"]])}
            database = run / t["scenario_id"] / ("append.sqlite3" if variant == "B0" else "versioned.sqlite3")
            with SQLiteStore(database, read_only=True) as store:
                for q in t["retrieval"][variant]:
                    paths_returned.extend(audit_retrieval(q, cases[q["query_id"]], store,
                        fact_budget=frozen["pilot"]["fact_budget"], context_chars=frozen["pilot"]["context_chars"]))
                    prediction = next(p for p in predictions if p.query_id == q["query_id"])
                    if "unknown_explanation" in q:
                        query, source_map = cases[q["query_id"]].model_input()
                        user = "actor_" + sha256(t["scenario_id"].encode()).hexdigest()[:16]
                        selected_records = tuple(EvidenceRecord(
                            MemoryFact.model_validate_json(json.dumps(r["fact"])), tuple(r["event_ids"]), r["revision"]
                        ) for r in q["selected"])
                        checked = audit_unknown_explanation(q["unknown_explanation"], query, parse_query(query), store, user,
                            all_records=records_at(store, user, query), selected=selected_records,
                            fact_budget=frozen["pilot"]["fact_budget"], context_chars=frozen["pilot"]["context_chars"])
                        if (prediction.status != "ok" or prediction.answer_kind != "UNKNOWN"
                                or prediction.explanation != checked["message"]
                                or set(prediction.evidence_event_ids) != {source_map[e] for e in checked["event_ids"]}):
                            raise ValueError("UNKNOWN prediction disagrees with persisted explanation")
                    elif prediction.explanation is not None:
                        raise ValueError("UNKNOWN explanation trace is missing")
        temporal = Counter(p["temporal_state"] for p in paths_returned)
        shared_writes = all(len(set(item.values())) == 1 and next(iter(item.values())) ==
            sha256(json.dumps(cp["versioned"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            for t in traces for cp in t["states"] for item in [cp["write_state_sha256"]])
        performance = {"p50_query_ms": percentile([p.elapsed_ms for p in predictions], .5),
                       "p95_query_ms": percentile([p.elapsed_ms for p in predictions], .95),
                       "timing_scope": "marginal wall time in shared-cache execution; not independent cold baseline latency"}
        full.update(evaluation_mode="stateful_dev_pilot", selected_scenario_count=len(selected), selected_query_count=len(details),
            selected_dev_diagnostics=metrics,
            proposed_compatible_dev_diagnostics=_aggregate([d for d in details if d["query_id"] in proposed]),
            graph_query_diagnostics=_aggregate(graph_details),
            native_actions=None if variant == "B0" else native_actions(traces, annotations["dev_native_units_v1.json"]),
            protected_state_diagnostics=protected_states(traces, annotations["dev_state_units_v1.json"], variant),
            original_episode_retention=source_retention(traces, blind, variant),
            path_diagnostics={"returned_paths": len(paths_returned), "temporal_states": dict(temporal),
                "connected": fraction(sum(p["connected"] for p in paths_returned), len(paths_returned)),
                "definitely_temporally_invalid": fraction(temporal["invalid"], len(paths_returned)),
                "proven_temporally_certain": fraction(temporal["certain"], len(paths_returned)),
                "note": "Unknown boundaries stay uncertain. Connectivity does not establish independently annotated path sufficiency."},
            shared_write_trace_verified=shared_writes, performance=performance,
            uncomputed_metrics=["formal_native_action_macro_f1", "formal_actual_wrong_overwrite", "full_gold_historical_version_integrity",
                                "expired_fact_answer_use", "independently_annotated_fact_path_sufficiency"],
            note="Development diagnostics; proposed units and state/action labels await human review. All dev denominators and missing predictions retained.")
        reports[variant] = full
        write_json(run / f"{variant}-score.json", full)
    from temporal_memory.evaluation.runner import CallObservation
    observations = tuple(CallObservation.model_validate_json(json.dumps(c)) for c in metadata["calls"])
    calls = summarize_calls([QueryPrediction(query_id="call-ledger", status="not_supported", elapsed_ms=0.0, calls=observations)])
    grouped = defaultdict(list)
    for call in observations:
        grouped[call.task].append(call)
    calls["by_task"] = {task: {"attempts":len(items),"errors":dict(Counter(c.error_code for c in items if c.error_code)),
        "prompt_tokens_known_sum":sum(c.prompt_tokens or 0 for c in items),"completion_tokens_known_sum":sum(c.completion_tokens or 0 for c in items),
        "total_tokens_known_sum":sum(c.total_tokens or 0 for c in items),"p50_latency_ms":percentile([c.latency_ms for c in items],.5),
        "p95_latency_ms":percentile([c.latency_ms for c in items],.95)} for task,items in grouped.items()}
    # The pilot takes one of eight dev scenarios per category; full dataset has
    # twenty per category. This is a scaling estimate, not an executed batch.
    exhausted=any(w.get("error_code")=="pilot_budget_exhausted" for t in traces for w in t['writes'])
    representative=(len(selected)==7 and {blind[sid]['category'] for sid in selected}=={f'S{i}' for i in range(1,8)})
    can_scale=frozen['execution_mode']=='live' and representative and not exhausted
    calls["full_scale_estimate"] = {"basis":"1 selected / 20 total scenarios per category; shared extraction/write and exact-vector cache as in this run",
        "available":can_scale, "scenario_factor":20 if can_scale else None,
        "qwen_calls":20*calls["by_kind"]["chat"]["count"] if can_scale else None,
        "bge_calls":20*calls["by_kind"]["embedding"]["count"] if can_scale else None,
        "tokens_by_kind": {kind:{field:(values['known_sum']*20 if values['complete'] and can_scale else None)
            for field,values in row.items() if field in {'prompt_tokens','completion_tokens','total_tokens'}} for kind,row in calls['by_kind'].items()},
        "total_cost":None,"budget_exhausted":exhausted,
        "limits":"Unavailable for a stopped budget run or Mock. Cache reuse, input lengths, unsupported tasks and errors vary; one scenario per category has no reliable statistical interval."}
    calls['full_scale_estimate']['engineering_request_ceiling']={
        'basis':'560 events, at most 8 candidates/event, at most 2 chat attempts; 760 queries x 4 variants. An upper bound before budget guards, not an empirical forecast.',
        'qwen_calls':560*2*(1+8), 'bge_calls':560*8+760*4,
        'qwen_completion_tokens_at_configured_limit':560*2*(1+8)*frozen['runtime']['generation']['max_tokens'],
        'prompt_tokens':None, 'money':None}
    summary = {"execution_mode":frozen["execution_mode"],"formal_experiment":False,"selected_scenarios":metadata["completed_scenarios"],
        "full_dev_queries":304,"selected_queries":next(iter(reports.values()))["selected_query_count"],
        "track_a_approved_count":next(iter(reports.values()))["track_a_approved_count"],
        "variants":{v:{"selected_accuracy":r["selected_dev_diagnostics"]["accuracy"],
            "proposed_compatible_accuracy":r["proposed_compatible_dev_diagnostics"]["accuracy"],
            "graph_accuracy":r["graph_query_diagnostics"]["accuracy"],"execution_status":r["selected_dev_diagnostics"]["execution_status"],
            "shared_writes_verified":r["shared_write_trace_verified"]} for v,r in reports.items()},
        "call_observations":calls,"cache_reuse_observations":metadata["cache_hits"],
        "scenario_execution":{t['scenario_id']:{'candidate_actions_count':sum('request' in w for w in t['writes']),
            'event_errors':dict(Counter(w['error_code'] for w in t['writes'] if 'error_code' in w))} for t in traces},
        "cost_note":"No price/actual bill configured; monetary cost remains unknown.",
        "review_status":"engineering_dev_diagnostics_pending_human_review"}
    write_json(run / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",type=Path,required=True)
    args=parser.parse_args()
    result=score_run(args.run)
    print(json.dumps({"summary":str(args.run / "summary.json"),"actual_calls":result["call_observations"]["actual_calls"],"formal_experiment":False}))
