"""Offline Stage C: frozen parsed observations, controlled models, fixed V3 scoring.

Replay has no reference-answer parameter. Oracle-side scoring runs only after
all predictions have been produced. No HTTP/provider construction or writes to
historical experiment databases occur in this module.
"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from types import ModuleType
from zipfile import ZipFile

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.experiment import EvidenceRecord, VARIANTS, records_at
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.reliable_regression import digest, freeze_policy_contexts, input_lock, load_protocol, read, write_new
from temporal_memory.evaluation.runner import QueryPrediction
from temporal_memory.evaluation.unknown import audit_unknown_explanation, explain_unknown
from temporal_memory.extraction.llm import AnalysisOutput, ExtractionOutput, LLMExtractor
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage import SQLiteStore


VERSION = "phase5-minimal-repairs-v1"
RUNS = ("live-dev-v1", "live-dev-v2", "structured-v1", "structured-v2")


def _model(model, value):
    return model.model_validate_json(json.dumps(value, ensure_ascii=False))


def _frozen_extractor(run):
    name = "_frozen_extractor_" + run.name.replace("-", "_")
    source = "src/temporal_memory/extraction/llm.py"
    expected = read(run / "configuration.json")["code_sha256"][source]
    code, snapshot_name = None, None
    for snapshot_name in ("source_snapshot.zip", "scoring_source_snapshot.zip"):
        if not (run / snapshot_name).is_file():
            continue
        with ZipFile(run / snapshot_name) as archive:
            content = archive.read(source)
        if sha256(content).hexdigest() == expected:
            code = content
            break
    if code is None:
        raise ValueError("no source snapshot matches the frozen extractor hash")
    module = ModuleType(name)
    sys.modules[name] = module  # needed by dataclasses / Pydantic annotation resolution
    exec(compile(code, name + ".py", "exec"), module.__dict__)
    return module.LLMExtractor, sha256(code).hexdigest(), snapshot_name


def replay_extraction_validation(trace, predicates, old_extractor):
    """Reconstructed parsed packets, NOT original byte-for-byte model responses.

    When an extractor's uncertainty flag is unavailable, the persisted combined
    pipeline flag is retained conservatively and explicitly labelled.
    """
    by_event = {}
    for write in trace["writes"]:
        if "request" in write:
            by_event.setdefault(write["event_id"], []).append(write["request"])
    details = []
    for event_id, requests in by_event.items():
        packet = []
        for request in requests:
            fact, evidence = request["candidate"], request["extraction_evidence"]
            packet.append({k: fact[k] for k in ("subject", "predicate", "object", "modality", "condition")} | {
                k: evidence[k] for k in ("evidence_text", "start_expression", "end_expression")
            } | {"uncertain": request["analysis"]["uncertain"]})
        source = _model(Episode, requests[0]["episode"])
        subjects = ("user", *dict.fromkeys(re.findall(r'[“"]([^”"]+)[”"]', source.source_text)))
        content = json.dumps({"memories": packet}, ensure_ascii=False)
        row = {"event_id": event_id, "candidate_count": len(packet), "observation": "saved_parsed_packet_reconstruction",
               "original_raw_response_available": False,
               "uncertainty_scope": "persisted extractor OR analyzer flag; false proves both false, true does not identify which",
               "raw_modalities": [m["modality"] for m in packet]}
        for label, implementation in (("before", old_extractor), ("after", LLMExtractor)):
            backend = MockChatBackend([content])
            try:
                result = implementation(StructuredGenerator(backend, max_attempts=1), predicates, subjects=subjects).extract(source)
                row[label] = {"status": "valid", "modalities": [c.fact.modality for c in result.candidates]}
            except StructuredOutputError as error:
                row[label] = {"status": error.attempts[-1].status, "modalities": None,
                              "validation_field": error.attempts[-1].validation_field}
        row["requires_new_model_response"] = row["before"]["status"] == "valid" and row["after"]["status"] != "valid"
        details.append(row)
    return details


def replay_unknown(run, trace, cases, variant, predictions, *, fact_budget, context_chars):
    """Replay only evidence explanations. Kind/value/status are held invariant."""
    from temporal_memory.evaluation.protocol import parse_query
    from temporal_memory.evaluation.state_scoring import audit_retrieval

    old_trace = {t["query_id"]: t for t in trace["retrieval"][variant]}
    database = run / trace["scenario_id"] / ("append.sqlite3" if variant == "B0" else "versioned.sqlite3")
    user = "actor_" + sha256(trace["scenario_id"].encode()).hexdigest()[:16]
    result, diagnostics = [], []
    with SQLiteStore(database, read_only=True) as store:
        for previous in predictions:
            current = previous
            if previous.status == "ok" and previous.answer_kind == "UNKNOWN":
                case = cases[previous.query_id]
                original = old_trace[previous.query_id]
                audit_retrieval(original, case, store, fact_budget=fact_budget, context_chars=context_chars)
                selected = tuple(EvidenceRecord(_model(MemoryFact, r["fact"]), tuple(r["event_ids"]), r["revision"]) for r in original["selected"])
                query, mapping = case.model_input()
                explanation = explain_unknown(store, user, query, parse_query(query), selected, records_at(store, user, query),
                    fact_budget=fact_budget, context_chars=context_chars)
                audit_unknown_explanation(explanation, query, parse_query(query), store, user,
                    all_records=records_at(store, user, query), selected=selected, fact_budget=fact_budget, context_chars=context_chars)
                payload = previous.model_dump() | {"explanation": explanation["message"], "uncertainty_reason": explanation["category"],
                    "evidence_event_ids": tuple(mapping[e] for e in explanation["event_ids"])}
                current = QueryPrediction.model_validate(payload)
                diagnostics.append({"query_id": case.query_id, "before_event_ids": list(previous.evidence_event_ids),
                                    "after_event_ids": list(current.evidence_event_ids), "explanation": explanation})
            if (current.status, current.answer_kind, current.value) != (previous.status, previous.answer_kind, previous.value):
                raise ValueError("explanation replay changed answer semantics")
            result.append(current)
    return result, diagnostics


def run_repair_regression(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.exists() or not output.is_relative_to(root / "runs"):
        raise ValueError("use a new output directory under runs")
    locked = input_lock(root)
    blind = {r["scenario_id"]: r for r in ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip").rows("blind", "dev")}
    cases = {c.query_id: c for row in blind.values() for c in requests_from_scenario(row)}
    prepared, result = {}, {"report_version": VERSION, "formal_experiment": False, "additional_model_calls": 0,
        "purpose": "reliable minimal repairs, not algorithm advantage or new real-model quality",
        "runs": {}, "source_sha256": {}, "input_immutability": {"checked_files": len(locked), "unchanged": None}}
    code_names = ["src/temporal_memory/extraction/llm.py", "src/temporal_memory/extraction/structured.py",
                  "src/temporal_memory/evaluation/unknown.py", "src/temporal_memory/evaluation/experiment.py",
                  "src/temporal_memory/evaluation/runner.py", "src/temporal_memory/evaluation/repair_regression.py",
                  "src/temporal_memory/contracts/inference.py", "src/temporal_memory/providers/config.py",
                  "scripts/score_phase5_run.py", "scripts/verify_minimal_repairs.py", "tests/test_minimal_repairs.py"]
    result["source_sha256"] = {p: digest(root / p) for p in code_names}
    for name in RUNS:
        run = root / "runs/phase5" / name
        config, meta = read(run / "configuration.json"), read(run / "run.json")
        old_extractor, old_sha, snapshot_name = _frozen_extractor(run)
        old_types = old_extractor.extract.__globals__
        schemas_equal = all(old_types[k].model_json_schema() == value.model_json_schema()
                            for k, value in (("ExtractionOutput", ExtractionOutput), ("AnalysisOutput", AnalysisOutput)))
        if not schemas_equal:
            raise ValueError("extraction/relation output schema changed; this repair must retain existing schema")
        traces = [read(run / sid / "trace.json") for sid in meta["completed_scenarios"]]
        observations = [row for trace in traces for row in replay_extraction_validation(trace, config["runtime"]["predicates"], old_extractor)]
        policy_contexts = {t["scenario_id"]: freeze_policy_contexts(t, config["code_sha256"], root) for t in traces}
        prepared[name] = {}
        result["runs"][name] = {"mode": config["execution_mode"], "original_calls": meta["actual_calls"],
            "old_extractor_source_sha256": old_sha, "old_extractor_snapshot": snapshot_name, "schemas_unchanged": schemas_equal,
            "extraction_validation": observations,
            "validation_delta": [{"event_id": r["event_id"], "before": r["before"]["status"], "after": r["after"]["status"]}
                                 for r in observations if r["before"]["status"] != r["after"]["status"]],
            "policy_consistency": {"checked": sum(c.get("checked", 0) for c in policy_contexts.values()),
                                   "consistent": sum(c.get("consistent", 0) for c in policy_contexts.values())},
            "relation_action_paths": [{"event_id": c["event_id"], "candidate": c["request"]["candidate"],
                                       "intent": c["intent"], "relations": c["relations"], "stored_action": c["stored_action"],
                                       "unchanged_policy_action": c["declared_policy_replay_action"]}
                                      for context in policy_contexts.values() for c in context["contexts"]],
            "variants": {}}
        for variant in VARIANTS:
            predictions = [QueryPrediction.model_validate_json(line) for line in (run / f"{variant}.jsonl").read_bytes().splitlines() if line.strip()]
            after, explanations = [], []
            for trace in traces:
                subset = [p for p in predictions if cases[p.query_id].scenario_id == trace["scenario_id"]]
                repaired, details = replay_unknown(run, trace, cases, variant, subset,
                    fact_budget=config["pilot"]["fact_budget"], context_chars=config["pilot"]["context_chars"])
                after.extend(repaired)
                explanations.extend(details)
            prepared[name][variant] = (predictions, after)
            result["runs"][name]["variants"][variant] = {"answers_held_identical": True, "replayed_predictions": len(after),
                "unknown_explanations": explanations}
            target = output / name / f"{variant}.jsonl"
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as stream:
                stream.writelines(p.model_dump_json() + "\n" for p in after)
    # Oracle access begins only here, after replay outputs are frozen.
    protocol, gold_rows, evaluation_cases = load_protocol(root)
    from temporal_memory.evaluation.reliable import query_summary, score_query_v3
    from temporal_memory.evaluation.scoring import answer_matches, fraction
    expected = {q["query_id"]: q["expected"] for row in gold_rows.values() for cp in row["checkpoints"] for q in cp["queries"]}
    result["v3_protocol_sha256"] = digest(root / "experiments/annotations/dev_protocol_v3.json")
    result["approval_audit"] = protocol["approval_audit"]
    for name, variants in prepared.items():
        for variant, pair in variants.items():
            output_row = result["runs"][name]["variants"][variant]
            output_row["full_dev"] = {"total": len(evaluation_cases), "submitted": len(pair[1]), "missing": len(evaluation_cases) - len(pair[1]),
                                      "scope": "diagnostic, not formally approved full-dev benchmark"}
            for label, predictions in zip(("before", "after"), pair):
                indexed = {p.query_id: p for p in predictions}
                details = [score_query_v3(evaluation_cases[q["query_id"]], q["answer_reference"], q, indexed.get(q["query_id"])) for q in protocol["queries"]]
                output_row[label] = query_summary(details)
                output_row[label + "_details"] = details
                output_row["full_dev"][label + "_answer_accuracy"] = fraction(sum(
                    p.status == "ok" and answer_matches(expected[p.query_id], p) and set(p.evidence_event_ids) <=
                    {e.event_id for e in evaluation_cases[p.query_id].query.available_evidence} for p in predictions), len(evaluation_cases))
            output_row["by_category"] = {
                category: {label: query_summary([r for r in output_row[label + "_details"] if evaluation_cases[r["query_id"]].category == category])
                           for label in ("before", "after")} for category in ("S1", "S2", "S3", "S4", "S5", "S6", "S7")}
            if output_row["before"]["answer_accuracy"] != output_row["after"]["answer_accuracy"]:
                raise ValueError("fixed answer metric changed during explanation-only replay")
    result["limits"] = [
        "S1 prompt/cardinality changes require a new model response; saved complementary relations are not rewritten.",
        "S2 saved mislabelled plan is now rejected for re-evaluation, never automatically converted to a fact. Real recovery rate is unmeasured.",
        "Parsed observations are not original response bytes; original rejected replies are unavailable.",
        "UNKNOWN replay holds statuses/kinds/values/writes fixed and only repairs explanatory evidence under the same budget.",
        "No claim of new real-model or algorithm accuracy, formal action F1, full state correctness, or graph advantage.",
    ]
    live = read(root / "runs/phase5/live-dev-v2/configuration.json")["runtime"]
    result["proposed_real_regression"] = {
        "approved": False, "scope": ["TM-S1-001", "TM-S2-001", "TM-S6-001"], "events": 12, "queries": 15,
        "models": {"chat": live["chat"]["model_id"], "embedding": live["embedding"]["model_id"]},
        "estimated_actual_requests": {"chat": 32, "embedding": 20, "total": 52, "basis": "rough 3/7 scaling from historical 75+46; not a completion or cost guarantee"},
        "proposed_request_cap": 80, "max_attempts": 2, "proposed_error_cap": 6,
        "paired_pre_post_if_separately_authorized": {"rough_total_requests": 104, "proposed_total_cap": 160,
            "note": "two frozen runs, each with the same baseline definitions/model/budget; no paid run approved"},
        "output_token_options": {"historical": 2048, "proposed": 4096,
                                 "rule": "choose once before calls, identical for all baselines; no unlabelled comparison with historical 2048 as a prompt-only causal test"},
        "generation_control": {"temperature": 0, "seed": 0, "response_mode": "json_schema", "enable_thinking": False},
        "evidence_budget": {"facts": 3, "context_chars": 8000, "diagnostic_assertions_count": True},
        "currency": None, "estimated_cost": None, "missing": "service rates, currency, bill and explicit paid regression authorization",
        "no_same_cap_truncation_retry": True, "formal_validation_test": False,
    }
    if any(digest(root / p) != value for p, value in locked.items()):
        raise ValueError("historical input changed during offline repair")
    result["input_immutability"]["unchanged"] = True
    write_new(output / "input_lock.json", locked)
    write_new(output / "report.json", result)
    return result
