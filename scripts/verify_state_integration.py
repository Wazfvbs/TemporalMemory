"""Replay saved assertions through the actual persisted state API, with no API.

Old model replies, scores, gold and approved query scope remain unchanged. This
compares the new main state entry with accepted stage 1 semantic diagnostics.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.contracts import Episode
from temporal_memory.contracts.layered import parse_assertion
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.providers.config import load_settings
from temporal_memory.storage.state import StateStore


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "experiments/reports/phase5_layered_live_validation_v1.json"
SOURCES = "experiments/fixtures/assertion_v3/saved_replies_v1.json"
STAGE1 = "experiments/reports/phase5_temporal_semantics_stage1_v1.json"
SLOTS = {"TM-S2-001": "primary_office_city", "TM-S6-001": "primary_residence"}


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def run(root, output, *, locked=None):
    locked = locked or {}
    def verify():
        changed = [p for p, h in locked.items() if not (root / p).is_file() or fingerprint(root / p) != h]
        if changed:
            raise ValueError("frozen experiment inputs changed: " + ", ".join(changed))
    verify()
    archive = json.loads((root / ARCHIVE).read_text(encoding="utf-8"))
    source = json.loads((root / SOURCES).read_text(encoding="utf-8"))
    baseline = {q["query_id"]: q["after"] for q in json.loads((root / STAGE1).read_text(encoding="utf-8"))["queries"]}
    config = load_settings(root / "configs/assertion.runtime.v3.json")
    output.mkdir(parents=True, exist_ok=False)
    results, annotations, probes, databases = [], [], [], {}
    for scene in source["scenes"]:
        sid = scene["scenario_id"]
        if sid not in SLOTS:
            continue
        db = output / (sid + ".sqlite3")
        records = [parse_assertion(json.dumps(r, ensure_ascii=False)) for r in archive["validated_assertion_records"][sid]]
        events = {e["event_id"]: e for e in scene["events"]}
        with StateStore(db) as store:
            service = StateMemoryManager(store, config.policy)
            for record in records:
                event = events[scene["trace"]["source_map"][record.episode_id]]
                moment = datetime.fromisoformat(event["recorded_at"])
                episode = Episode(episode_id=record.episode_id, user_id=record.user_id, source_type="synthetic_dev",
                                  source_text=event["text"], recorded_at=moment, created_at=moment)
                with store.transaction():
                    store.add_episode(episode)
                    store.add_assertion(record)
                query = TemporalRequest(user_id=record.user_id, subject="user", predicate=SLOTS[sid],
                    mode="latest_known", known_as_of=record.known_at, reference_at=record.known_at,
                    evaluated_at=store.now(), interpretation="reanalysis")
                decision = service.query_state(query, decision_id="probe_" + record.assertion_id)
                probes.append(dict(scenario_id=sid, episode_id=record.episode_id, decision=decision.model_dump(mode="json")))
            before = tuple(r.model_dump_json() for r in store.assertions(records[0].user_id))
            for checkpoint in scene["checkpoints"]:
                for raw in checkpoint["queries"]:
                    if raw["query_type"] not in {"CURRENT_STATE", "HISTORICAL_STATE", "BITEMPORAL_STATE"}:
                        continue
                    known = datetime.fromisoformat(raw["known_as_of"])
                    day = date.fromisoformat(raw["valid_at"]) if raw["valid_at"] else None
                    query = TemporalRequest(user_id=records[0].user_id, subject="user", predicate=SLOTS[sid],
                        mode="strict_history" if day else "latest_known", known_as_of=known, valid_on=day,
                        reference_at=None if day else known, evaluated_at=store.now(), interpretation="reanalysis")
                    decision = service.query_state(query, decision_id=raw["query_id"])
                    after = decision.resolution.model_dump(mode="json")
                    same = all(after[key] == baseline[raw["query_id"]][key]
                               for key in ("status", "value", "supports", "assertion_ids", "episode_ids", "assumptions", "gaps"))
                    if not same or store.replay_decision(decision) != decision.resolution:
                        raise ValueError("primary state API diverged from accepted semantics")
                    visible = {r.assertion_id for r in store.assertions(records[0].user_id, known_at=known)}
                    if not set(after["assertion_ids"]) <= visible:
                        raise ValueError("future evidence leaked")
                    results.append(dict(query_id=raw["query_id"], stage1_status=baseline[raw["query_id"]]["status"],
                        stage1_value=baseline[raw["query_id"]]["value"], decision=decision.model_dump(mode="json"),
                        matches_stage1=True, frozen_replay_verified=True, future_references=0))
            if before != tuple(r.model_dump_json() for r in store.assertions(records[0].user_id)):
                raise ValueError("source assertions changed")
            annotations.extend(a.model_dump(mode="json") for a in store.annotations(records[0].user_id, evaluated_at=store.now()))
            if store.list_latest(records[0].user_id):
                raise ValueError("saved assertion replay must not masquerade as new model update decisions")
        # Reopen using the real read-only entry and verify persisted decisions.
        with StateStore(db, read_only=True) as store:
            for decision in store.decisions(records[0].user_id):
                store.replay_decision(decision)
        databases[db.name] = fingerprint(db)
    verify()
    report = dict(version="phase5-temporal-state-stage2-v1", formal_experiment=False, new_model_calls=0,
        approved_scope_changed=False, evaluation_unit="saved_assertions_through_primary_state_api_not_new_baseline_scores",
        frozen_files_verified=len(locked), source_sha256={p: fingerprint(root / p) for p in (ARCHIVE, SOURCES, STAGE1)},
        databases_sha256=databases, queries=results, annotations=annotations, per_event_probes=probes,
        limits=["Old B0/B2/Ours and their scores are unchanged.",
            "Archived assertions are not newly generated model responses or relation decisions.",
            "Retrospective reanalysis is distinct from replaying an actually stored decision.",
            "P4 graph projection has not been connected to state decisions."])
    files = ["contracts/state.py", "storage/state.py", "memory/state.py", "providers/state.py"]
    names = ["src/temporal_memory/" + p for p in files] + ["scripts/verify_state_integration.py",
        "scripts/run_state_memory.py", "scripts/query_state_memory.py", "tests/test_state_integration.py"]
    report["implementation_sha256"] = {p: fingerprint(root / p) for p in names}
    with (output / "report.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--lock")
    args = parser.parse_args()
    locked = json.loads((ROOT / args.lock).read_text(encoding="utf-8")) if args.lock else {}
    report = run(ROOT, ROOT / args.output, locked=locked)
    print(json.dumps(dict(version=report["version"], queries=len(report["queries"]),
        probes=len(report["per_event_probes"]), new_model_calls=0, frozen_files_verified=len(locked))))


if __name__ == "__main__":
    main()
