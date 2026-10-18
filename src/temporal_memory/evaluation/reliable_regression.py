"""Read-only replay of frozen observations against source-reviewed V3 rules."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.contracts import IngestRequest, MemoryFact
from temporal_memory.evaluation.adjudication import AI_REPORT, load_ratification
from temporal_memory.evaluation.data import ArchiveDataset, blind_projection, strict_loads
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.reliable import (
    VERSION, action_metrics, conjunct, evidence_verdict, extraction_verdict, query_summary,
    score_query_v3, state_verdict, typed_object,
)
from temporal_memory.evaluation.runner import QueryPrediction
from temporal_memory.evaluation.scoring import answer_matches, fraction
from temporal_memory.memory.models import PolicyConfig
from temporal_memory.memory.policy import ConservativePolicy


PROTOCOL = "experiments/annotations/dev_protocol_v3.json"
POLICY_CASES = "experiments/annotations/dev_policy_cases_v3.json"
VARIANTS = ("B0", "B2", "Ours", "Ours_no_path_time")


def read(path):
    return strict_loads(Path(path).read_bytes())


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def from_json(model, value):
    return model.model_validate_json(json.dumps(value, ensure_ascii=False, allow_nan=False))


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def load_protocol(root):
    root = Path(root)
    protocol = read(root / PROTOCOL)
    if protocol["protocol_version"] != VERSION or any(digest(root / p) != h for p, h in protocol["source_sha256"].items()):
        raise ValueError("V3 source/protocol pin mismatch")
    dataset = ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip")
    if dataset.sha256 != protocol["archive_sha256"]:
        raise ValueError("V3 archive mismatch")
    accepted = load_ratification(root, read(root / AI_REPORT), digest(root / AI_REPORT))
    reviews = read(root / "experiments/annotations/dev_review_v2.json")
    audit = protocol["approval_audit"]
    if (accepted is None or accepted["adjudication_sha256"] != audit["adjudication_sha256"]
            or accepted["query_reviews_sha256"] != audit["review_v2_sha256"]
            or set(accepted["adjudication"]["approved_query_ids"]) != set(audit["approved_query_ids"])
            or len(protocol["queries"]) != audit["count"] or audit["count"] != 19
            or audit["protocol_version"] != reviews["protocol_version"]
            or audit["approved_scopes"] != accepted["adjudication"]["approved_metric_scopes"]
            or audit["scope_changed"] is not False):
        raise ValueError("V3 changed the approved scope")
    rows = {r["scenario_id"]: r for r in dataset.rows("data", "dev")}
    cases = {c.query_id: c for row in rows.values() for c in requests_from_scenario(blind_projection(row))}
    originals = {q["query_id"]: q for row in rows.values() for cp in row["checkpoints"] for q in cp["queries"]}
    refs = {q["query_id"]: q for q in protocol["queries"]}
    if len(refs) != len(protocol["queries"]) or set(refs) != set(audit["approved_query_ids"]):
        raise ValueError("duplicate, omitted or expanded query references")
    for qid, reference in refs.items():
        case = cases[qid]
        review = next(q for q in reviews["queries"] if q["query_id"] == qid)
        if (reference["answer_reference"] != originals[qid]["expected"]
                or datetime.fromisoformat(reference["known_as_of"]) != case.query.known_as_of
                or reference["public_query_sha256"] != review["public_query_sha256"]):
            raise ValueError("V3 altered an original answer or query cutoff")
        evidence_verdict(reference, (), {e.event_id for e in case.query.available_evidence}, execution_status="missing")
    return protocol, rows, cases


def controlled_policy_regression(root):
    fixtures = read(Path(root) / POLICY_CASES)
    expected, actual, details = [], [], []
    for case in fixtures["cases"]:
        request = from_json(IngestRequest, case["request"])
        candidates = tuple(from_json(MemoryFact, f) for f in case["candidates"])
        decision = ConservativePolicy(from_json(PolicyConfig, case["policy_config"])).decide(request, candidates)
        expected.append(case["expected_action"])
        actual.append(decision.action.value)
        details.append({"unit_id": case["unit_id"], "expected": case["expected_action"], "observed": decision.action.value,
                        "passed": case["expected_action"] == decision.action.value})
    return {**action_metrics(expected, actual), "details": details,
            "scope": "controlled input fixtures only, not model-native action gold"}


def freeze_policy_contexts(trace, frozen_code, root):
    """Recover exact write-boundary candidates from persisted revision history.

    Model analysis snapshots belong to prepare-time. The manager additionally
    includes complete attribute hits, relation IDs and target at write-time.
    Revision update IDs preserve order for messages with multiple candidates.
    """
    source = "src/temporal_memory/memory/policy.py"
    manager = "src/temporal_memory/memory/manager.py"
    if any(frozen_code.get(name) != digest(Path(root) / name) for name in (source, manager)):
        return {"status": "incompatible_frozen_policy_version", "contexts": [], "execution_errors": []}
    completed, contexts, failures = set(), [], []
    for state in trace["states"]:
        for write in [w for w in trace["writes"] if w["event_id"] == state["after_event_id"]]:
            if "request" not in write:
                failures.append({"event_id": write["event_id"], "status": write.get("status"), "error_code": write.get("error_code")})
                continue
            request = from_json(IngestRequest, write["request"])
            snapshot = []
            for history in state["versioned"]["histories"].values():
                prior = [h for h in history if h["update_id"] in completed]
                if prior:
                    snapshot.append(from_json(MemoryFact, max(prior, key=lambda h: h["revision"])["fact"]))
            ids = {f.fact_id for f in snapshot if (f.subject, f.predicate) == (request.candidate.subject, request.candidate.predicate)}
            ids.update(r.fact_id for r in request.analysis.relations)
            if request.analysis.target_fact_id in {f.fact_id for f in snapshot}:
                ids.add(request.analysis.target_fact_id)
            if not ids <= {f.fact_id for f in snapshot}:
                raise ValueError("cannot reconstruct write candidates from saved revisions")
            candidates = tuple(f for f in snapshot if f.fact_id in ids)
            config = from_json(PolicyConfig, write["outcome"]["policy_config"])
            replay = ConservativePolicy(config).decide(request, candidates)
            actual = write["outcome"]["event"]
            contexts.append({"request_id": request.request_id, "event_id": write["event_id"], "request": write["request"],
                "candidates": [f.model_dump(mode="json") for f in candidates], "policy_config": config.model_dump(mode="json"),
                "stored_action": actual["action"], "declared_policy_replay_action": replay.action.value,
                "consistent": actual["action"] == replay.action.value and set(actual["affected_fact_ids"]) == set(replay.affected_fact_ids),
                "intent": request.analysis.intent, "relations": [r.model_dump(mode="json") for r in request.analysis.relations]})
            completed.add(request.request_id)
    return {"status": "frozen_actual_inputs", "contexts": contexts, "execution_errors": failures,
            "consistent": sum(c["consistent"] for c in contexts), "checked": len(contexts),
            "note": "Agreement is conditional execution consistency, not proof that model relation/intent or final state is correct."}


def score_extraction(trace, references):
    details, extras = [], []
    for event_id in sorted({r["event_id"] for r in references}):
        refs = [r for r in references if r["event_id"] == event_id]
        writes = [w for w in trace["writes"] if w["event_id"] == event_id]
        candidates = [w for w in writes if "request" in w]
        consumed = set()
        for ref in refs:
            match = next((i for i, w in enumerate(candidates) if i not in consumed and all(
                w["request"]["candidate"][k] == ref[k] for k in ("subject", "predicate")) and
                typed_object(ref["predicate"], w["request"]["candidate"]["object"]) == typed_object(ref["predicate"], ref["object"])), None)
            if match is None:
                details.append({"reference_id": ref["reference_id"], "event_id": event_id, "status": "missing_candidate",
                                "meaning": "no unused candidate matches reference subject/predicate/typed object; not necessarily an absent model response",
                                "event_execution_error": next((w.get("error_code") for w in writes if "request" not in w), None)})
                continue
            consumed.add(match)
            request = candidates[match]["request"]
            result = extraction_verdict(ref, request["candidate"], source_event_id=trace["source_map"].get(request["candidate"]["source_episode_id"]),
                                        recorded_at=ref["record_time"], uncertain=request["analysis"]["uncertain"])
            details.append({"reference_id": ref["reference_id"], "event_id": event_id, "status": "observed", **result})
        extras.extend({"event_id": event_id, "candidate": w["request"]["candidate"]} for i, w in enumerate(candidates) if i not in consumed)
    observed = [d for d in details if d["status"] == "observed"]
    return {"reference_units": len(details), "observed": len(observed), "missing": len(details) - len(observed),
            "extra_candidates": extras, "modality_errors": sum(d["fields"]["modality"] is False for d in observed),
            "unknown_modalities": sum(d["fields"]["modality"] is None for d in observed),
            "unknown_conditions": sum(d["fields"]["condition"] is None for d in observed),
            "strict_verified_lower_bound": fraction(sum(d["strict_verified"] is True for d in observed), len(details)),
            "semantic_content_matches": sum(d["fields"]["object_typed"] for d in observed), "details": details}


def score_states(trace, references, row, key):
    details = []
    for unit in references:
        state = next(s for s in trace["states"] if s["checkpoint_id"] == unit["checkpoint_id"])
        cp = next(c for c in row["checkpoints"] if c["checkpoint_id"] == unit["checkpoint_id"])
        known = datetime.fromisoformat(cp["knowledge_cutoff"])
        visible = {e["event_id"] for e in row["events"] if e["event_id"] in cp["available_event_ids"] and datetime.fromisoformat(e["recorded_at"]) <= known}
        stored = state[key]
        eligible = []
        for fid, history in stored["histories"].items():
            revisions = [h for h in history if datetime.fromisoformat(h["written_at"]) <= known]
            if not revisions:
                continue
            h = max(revisions, key=lambda h: h["revision"])
            fact = h["fact"]
            if all(fact[k] == unit[k] for k in ("subject", "predicate", "object")) and trace["source_map"][fact["source_episode_id"]] == unit["origin_event_id"]:
                sources = [trace["source_map"][s] for s in stored["sources"][fid]]
                assessment = state_verdict(unit, fact, source_ids=sources, visible_source_ids=visible,
                                           known_at=cp["knowledge_cutoff"], written_at=h["written_at"])
                assessment["fields"]["minimum_versions"] = len(revisions) >= unit["minimum_versions"]
                assessment["verified"] = conjunct(assessment["fields"].values())
                eligible.append(assessment)
        # Do not allow multiple same-triple variants to verify each other by accident.
        if len(eligible) == 1:
            result = eligible[0]
        elif not eligible:
            result = {"verified": False, "fields": {"materialized": False}}
        else:
            exact_modes = [e for e in eligible if e["fields"]["modality"]]
            result = exact_modes[0] if len(exact_modes) == 1 else {"verified": None, "fields": {"ambiguous_matching": None}}
        details.append({"unit_id": unit["unit_id"], **result})
    return {"units": len(details), "verified": sum(d["verified"] is True for d in details),
            "definite_mismatches": sum(d["verified"] is False for d in details),
            "unknown": sum(d["verified"] is None for d in details),
            "verified_lower_bound": fraction(sum(d["verified"] is True for d in details), len(details)), "details": details,
            "scope": "14 source-reviewed fragments; not complete state gold or a destructive-overwrite metric"}


def input_lock(root):
    root = Path(root)
    names = ["data/TemporalMemory-Eval-v0.1.0.zip", "TemporalMemory-Review-v1.zip"]
    names += [p.relative_to(root).as_posix() for folder in ("experiments/annotations", "experiments/reports", "runs/phase5")
              for p in (root / folder).rglob("*") if p.is_file()]
    return {name: digest(root / name) for name in sorted(set(names)) if (root / name).is_file()}


def run_regression(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError("use a new regression output directory")
    protocol, rows, cases = load_protocol(root)
    baseline_lock = input_lock(root)
    controlled = controlled_policy_regression(root)
    if not all(d["passed"] for d in controlled["details"]):
        raise ValueError("controlled policy regression failed before replay")
    # Model/scorer tests are a required gate before this command (see CLI).
    references = {q["query_id"]: q for q in protocol["queries"]}
    expected = {q["query_id"]: q["expected"] for row in rows.values() for cp in row["checkpoints"] for q in cp["queries"]}
    approved = set(protocol["approval_audit"]["approved_query_ids"])
    result = {"protocol_version": VERSION, "formal_experiment": False, "additional_model_calls": 0,
              "approval_audit": protocol["approval_audit"], "controlled_policy": controlled,
              "protocol_sha256": digest(root / PROTOCOL), "policy_cases_sha256": digest(root / POLICY_CASES),
              "scorer_source_sha256": {p: digest(root / p) for p in (
                  "src/temporal_memory/evaluation/reliable.py", "src/temporal_memory/evaluation/reliable_regression.py")},
              "runs": {}, "input_immutability": {"checked_files": len(baseline_lock), "unchanged": None},
              "limits": protocol["coverage_limits"] + ["Evidence groups are AI source-reviewed development annotations, not independently reviewed benchmark gold.",
                  "Missing extraction observations after a rejected transaction cannot be reconstructed from absent raw responses."]}
    reviews = read(root / "experiments/annotations/dev_review_v2.json")
    result["approval_records"] = []
    for qid in sorted(approved):
        record = next(q for q in reviews["queries"] if q["query_id"] == qid)
        canonical = json.dumps(cases[qid].archive_record(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        result["approval_records"].append({
            "query_id": qid, "approval_protocol": reviews["protocol_version"],
            "review_status": record["review_status"], "track_a_eligible": record["track_a_eligible"],
            "reviewer": record.get("reviewer"), "review_date": record.get("review_date"),
            "legacy_public_query_sha256": record["public_query_sha256"],
            "v3_canonical_public_input_sha256": sha256(canonical.encode("utf-8")).hexdigest(),
            "known_as_of": cases[qid].query.known_as_of.isoformat(),
            "visible_event_ids": [e.event_id for e in cases[qid].query.available_evidence],
            "note": "Legacy digest checked against pinned v2 record; V3 digest uses sorted compact UTF-8 QueryCase.archive_record JSON.",
        })
    for run in sorted((root / "runs/phase5").iterdir()):
        if not (run / "configuration.json").is_file():
            continue
        config, meta = read(run / "configuration.json"), read(run / "run.json")
        if config["pilot"]["split"] != "dev" or config["pilot"]["archive_sha256"] != protocol["archive_sha256"]:
            raise ValueError("foreign run source")
        traces = {sid: read(run / sid / "trace.json") for sid in meta["completed_scenarios"]}
        policies = {sid: freeze_policy_contexts(trace, config["code_sha256"], root) for sid, trace in traces.items()}
        extraction = {sid: score_extraction(trace, [f for f in protocol["fact_references"] if f["event_id"].startswith(sid + "-")]) for sid, trace in traces.items()}
        states = {key: {sid: score_states(trace, [s for s in protocol["state_units"] if s["scenario_id"] == sid], rows[sid], key)
                        for sid, trace in traces.items()} for key in ("B0", "versioned")}
        variants = {}
        for variant in VARIANTS:
            predictions = [QueryPrediction.model_validate_json(line) for line in (run / f"{variant}.jsonl").read_bytes().splitlines() if line.strip()]
            pred = {p.query_id: p for p in predictions}
            if len(pred) != len(predictions) or not pred.keys() <= cases.keys():
                raise ValueError("duplicate or foreign predictions")
            scored = [score_query_v3(cases[qid], expected[qid], references[qid], pred.get(qid)) for qid in sorted(approved)]
            variants[variant] = {"approved_19": query_summary(scored), "details": scored,
                                 "full_dev": {"total": len(cases), "submitted": len(pred), "missing": len(cases) - len(pred),
                                     "answer_accuracy_diagnostic": fraction(sum(
                                         p.status == "ok" and answer_matches(expected[qid], p) and
                                         set(p.evidence_event_ids) <= {e.event_id for e in cases[qid].query.available_evidence}
                                         for qid, p in pred.items()), len(cases)),
                                     "reviewed_capability_lower_bound": fraction(len(approved), len(cases)),
                                     "complete_capability_point_estimate": None,
                                     "scope": "Unapproved and unattempted units retained, not a formal full-dev benchmark."},
                                 "selected_38_reference": {"numerator": sum(p.status == "ok" and answer_matches(expected[qid], p) for qid, p in pred.items()), "denominator": 38}}
        result["runs"][run.name] = {"mode": config["execution_mode"], "original_calls": meta["actual_calls"],
            "policy_execution": {"checked": sum(p.get("checked", 0) for p in policies.values()),
                                 "mismatches": sum(p.get("checked", 0) - p.get("consistent", 0) for p in policies.values()),
                                 "incompatible_contexts": [sid for sid, p in policies.items() if p["status"] != "frozen_actual_inputs"]},
            "extraction": extraction, "final_states": states, "variants": variants,
            "execution_errors": [e for p in policies.values() for e in p["execution_errors"]]}
        write_new(output / run.name / "frozen_policy_contexts.json", policies)
    if any(digest(root / p) != h for p, h in baseline_lock.items()):
        raise ValueError("original input files changed during regression")
    result["input_immutability"]["unchanged"] = True
    write_new(output / "input_lock.json", baseline_lock)
    write_new(output / "report.json", result)
    return result
