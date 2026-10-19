"""Offline V3 diagnostics using all saved replies; no network or gold access.

Every old extraction attempt is replayed independently. Only the last recorded
attempt per event supplies the assertion-history diagnostic. Frozen relation
inputs are replayed separately: recovered facts change retrieval contexts, so
old relation replies cannot establish a new end-to-end baseline result.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.contracts import Episode, IngestRequest, MemoryFact, PolicyConfig
from temporal_memory.contracts.assertions import ModelAttemptRecord
from temporal_memory.extraction.assertions import AssertionExtractor
from temporal_memory.extraction.layered import LayeredExtractor, entity_registry
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError
from temporal_memory.memory.compatibility import CompatibilityPolicy
from temporal_memory.memory.retention import RetentionPolicy
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory


ROOT = Path(__file__).resolve().parents[1]


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root, locked):
    changed = [name for name, expected in locked.items() if not (root / name).is_file() or file_hash(root / name) != expected]
    if changed:
        raise ValueError("frozen inputs changed: " + ", ".join(changed))


def replay(source, reply, config, *, layered):
    observed = []
    backend = MockChatBackend([reply])
    generator = StructuredGenerator(backend, max_attempts=1,
        observer=lambda trace, response, notes: observed.append((trace, response, notes)))
    names = tuple(entity_registry(source.source_text, config.subjects).values())
    ext = (LayeredExtractor(generator, config.predicates, subjects=config.subjects,
                           entity_object_predicates=config.entity_object_predicates, object_kinds=config.object_kinds)
           if layered else AssertionExtractor(generator, config.predicates, subjects=names))
    try:
        result = ext.extract(source)
        rejected = observed[-1][2].get("rejected_items", [])
        return {"status": "partial" if rejected else "valid", "candidate_count": len(result.candidates),
                "rejected_items": rejected}, result.candidates, observed
    except StructuredOutputError as error:
        return {"status": "rejected", "candidate_count": 0, "error": error.attempts[-1].status}, (), observed


def export_fixture(root, execution, destination):
    """Explicit one-time export, never an implicit rewrite during verification."""
    scenes = json.loads((execution / "blind-inputs.json").read_text(encoding="utf-8"))
    contexts = json.loads((root / "experiments/reports/phase5_assertion_live_validation_v1.json").read_text(
        encoding="utf-8"))["current"]["conditional_policy_execution"]
    public = []
    origins = {str((execution / "blind-inputs.json").relative_to(root).as_posix()): file_hash(execution / "blind-inputs.json")}
    for scene in scenes:
        path = execution / scene["scenario_id"] / "trace.json"
        trace = json.loads(path.read_text(encoding="utf-8"))
        origins[path.relative_to(root).as_posix()] = file_hash(path)
        trimmed = {"source_map": trace["source_map"],
            "model_attempts": [{k: a[k] for k in ("attempt_id", "episode_id", "user_id", "trace", "response_text")}
                               for a in trace["model_attempts"] if a["trace"]["task"] == "extraction"],
            "writes": [{"event_id": w["event_id"], "request": w["request"]} for w in trace["writes"] if "request" in w]}
        public.append({k: scene[k] for k in ("scenario_id", "events", "checkpoints")} | {"trace": trimmed})
    frozen = {sid: {"contexts": [{k: c[k] for k in ("request_id", "candidates", "policy_config", "stored_action")}
                                for c in entry["contexts"]]} for sid, entry in contexts.items()}
    data = {"version": "saved-assertion-replies-v1", "description": "Unmodified historical replies and public source inputs; no gold",
            "source_file_sha256": origins, "scenes": public, "frozen_contexts": frozen}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def run(root, fixture_path, lock_path, output):
    locked = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path is not None else {}
    verify_inputs(root, locked)
    config = load_settings(root / "configs/assertion.runtime.v3.json")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    if fixture["version"] != "saved-assertion-replies-v1" or set(fixture) != {
            "version", "description", "source_file_sha256", "scenes", "frozen_contexts"}:
        raise ValueError("unexpected replay fixture protocol")
    scenes, frozen_contexts = fixture["scenes"], fixture["frozen_contexts"]
    output.mkdir(parents=True, exist_ok=False)
    attempts, events, policies, queries, assertions = [], [], [], [], []
    for scene in scenes:
        trace = scene["trace"]
        mapping = {v: k for k, v in trace["source_map"].items()}
        with AssertionStore(output / (scene["scenario_id"] + ".sqlite3")) as store:
            for event in scene["events"]:
                old_attempts = [a for a in trace["model_attempts"]
                    if a["episode_id"] == mapping[event["event_id"]] and a["trace"]["task"] == "extraction"]
                time = datetime.fromisoformat(event["recorded_at"])
                source = Episode(episode_id=mapping[event["event_id"]], user_id=old_attempts[0]["user_id"],
                    source_type="synthetic_dev", source_text=event["text"], recorded_at=time, created_at=time)
                with store.transaction():
                    store.add_episode(source)
                last_candidates = ()
                for attempt_index, old in enumerate(old_attempts):
                    raw = old["response_text"]
                    if sha256(raw.encode()).hexdigest() != old["trace"]["response_sha256"]:
                        raise ValueError("saved response hash mismatch")
                    before, _, _ = replay(source, raw, config, layered=False)
                    after, last_candidates, observed = replay(source, raw, config, layered=True)
                    attempts.append({"event_id": event["event_id"], "attempt": attempt_index + 1,
                        "original_response_sha256": old["trace"]["response_sha256"],
                        "original_model_trace": old["trace"], "before": before, "after": after})
                    with store.transaction():
                        new_trace, response, notes = observed[-1]
                        store.add_attempt(ModelAttemptRecord(attempt_id="offline_" + old["attempt_id"],
                            run_id="layered-offline-v1", episode_id=source.episode_id, user_id=source.user_id,
                            written_at=time, trace=new_trace, response_text=response,
                            diagnostics=notes | {"original_attempt_id": old["attempt_id"],
                                "input_kind": "unchanged_saved_v2_reply_not_new_model_generation"}))
                for candidate in last_candidates:
                    record = LayeredExtractor._record(source, candidate.raw, candidate.original, candidate.issues,
                        candidate.resolutions, candidate.observation_origin, candidate.transition_origin,
                        candidate.index, time)
                    with store.transaction():
                        store.add_assertion(record)
                events.append({"event_id": event["event_id"], "selection": "last_recorded_attempt_no_best_of",
                    "before": before, "after": after})
            # Replay policy ONLY on old exact request/candidate sets.
            for write in trace["writes"]:
                if "request" not in write:
                    continue  # Failed extractions never produced a policy unit.
                request = IngestRequest.model_validate_json(json.dumps(write["request"], ensure_ascii=False))
                # The original validated context is publicly audited in the old report.
                context = next(c for c in frozen_contexts[scene["scenario_id"]]["contexts"]
                               if c["request_id"] == request.request_id)
                candidates = tuple(MemoryFact.model_validate_json(json.dumps(f, ensure_ascii=False)) for f in context["candidates"])
                policy = PolicyConfig.model_validate_json(json.dumps(context["policy_config"]))
                old_decision = CompatibilityPolicy(policy).decide(request, candidates)
                new_decision = RetentionPolicy(policy).decide(request, candidates)
                if old_decision.action.value != context["stored_action"]:
                    raise ValueError("old policy no longer reproduces the frozen action")
                policies.append({"event_id": write["event_id"], "request_sha256": sha256(request.model_dump_json().encode()).hexdigest(),
                    "raw_retain": request.analysis.retain, "before": old_decision.model_dump(mode="json"),
                    "after": new_decision.model_dump(mode="json"), "evaluation_unit": "frozen_old_candidate_context"})
            user_id = source.user_id
            history = AssertionHistory(store, single_valued_predicates=config.policy.single_valued_predicates)
            predicates = sorted({a.memory.predicate for a in store.assertions(user_id)} & set(config.policy.single_valued_predicates))
            # Public structured times only. This isolates history from question parsing.
            for checkpoint in scene["checkpoints"]:
                for query in checkpoint["queries"]:
                    for predicate in predicates:
                        if predicate != "primary_residence":
                            continue
                        known = datetime.fromisoformat(query["known_as_of"])
                        answer = (history.at(user_id, "user", predicate, date.fromisoformat(query["valid_at"]), known_at=known)
                            if query["valid_at"] else history.latest_observation(user_id, "user", predicate, known_at=known))
                        visible = {a.assertion_id: a for a in store.assertions(user_id, known_at=known)}
                        if not set(answer.assertion_ids) <= set(visible):
                            raise ValueError("future evidence escaped the history boundary")
                        queries.append({"query_id": query["query_id"], "query_kind": "structured_assertion_history_diagnostic",
                            "valid_at": query["valid_at"], "known_as_of": query["known_as_of"],
                            "answer": answer.model_dump(mode="json"),
                            "evidence_event_ids": sorted(trace["source_map"][sid] for sid in answer.evidence_episode_ids),
                            "evidence_role": "user_assertions_or_derived_claims_not_accepted_facts"})
            if "primary_residence" in predicates:
                history.materialize(user_id, "user", "primary_residence", known_at=source.created_at)
            assertions.extend(a.model_dump(mode="json") for a in store.assertions(user_id))
    verify_inputs(root, locked)
    sources = sorted(p for folder in ("src", "scripts", "tests", "configs") for p in (root / folder).rglob("*")
                     if p.is_file() and p.suffix in {".py", ".json"})
    report = {"version": "phase5-layered-repairs-v1", "formal_p5_score": False,
        "additional_qwen_calls": 0, "additional_bge_calls": 0, "api_cost": 0,
        "input_protocol": "unchanged_saved_v2_replies", "runtime_protocol": "assertion-v3",
        "attempts": attempts, "events_last_attempt": events, "policy_replay": policies,
        "assertions": assertions, "structured_history_queries": queries,
        "attempt_status_before": dict(Counter(a["before"]["status"] for a in attempts)),
        "attempt_status_after": dict(Counter(a["after"]["status"] for a in attempts)),
        "event_status_before": dict(Counter(a["before"]["status"] for a in events)),
        "event_status_after": dict(Counter(a["after"]["status"] for a in events)),
        "assertion_count": len(assertions), "frozen_inputs_verified": len(locked),
        "fixture_sha256": file_hash(fixture_path),
        "original_artifact_lock_checked": lock_path is not None,
        "historical_sha256": locked, "source_sha256": {p.relative_to(root).as_posix(): file_hash(p) for p in sources},
        "limits": ["No new Qwen/BGE generation: new prompt accuracy and server schema support are unmeasured.",
            "No new baseline scores: recovered facts change relation/retrieval contexts.",
            "Native V3 schema fields are covered by Mock tests; legacy replay bridge is separately marked.",
            "UNKNOWN answer and evidence diagnostics do not alter the old V3 scoring protocol or gold.",
            "Partial events retain grounded items and quarantine others; they are not complete extraction successes."]}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", default="experiments/fixtures/assertion_v3/saved_replies_v1.json")
    parser.add_argument("--lock", help="Optional full historical lock; requires original ignored run artifacts")
    parser.add_argument("--export-from", help="Explicitly export a new fixture from an existing historical execution")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.export_from:
        export_fixture(ROOT, ROOT / args.export_from, ROOT / args.output)
        print(json.dumps({"fixture_exported": args.output, "real_api_calls": 0}))
        return
    result = run(ROOT, ROOT / args.fixture, ROOT / args.lock if args.lock else None, ROOT / args.output)
    print(json.dumps({k: result[k] for k in ("assertion_count", "event_status_before", "event_status_after",
        "attempt_status_before", "attempt_status_after", "frozen_inputs_verified")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
