"""Offline temporal sidecar replay over saved, validated real assertions.

Reads public source messages/query times and archived assertions, never expected
answers or gold. This is a semantic diagnostic, not a new B0/B2/Ours experiment.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.contracts import Episode
from temporal_memory.contracts.layered import parse_assertion
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.annotations import annotate
from temporal_memory.temporal.semantics import TemporalResolver


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "experiments/reports/phase5_layered_live_validation_v1.json"
SOURCES = "experiments/fixtures/assertion_v3/saved_replies_v1.json"
# Explicit structured diagnostic scope; IDs are never passed to the resolver.
SLOTS = {"TM-S2-001": "primary_office_city", "TM-S6-001": "primary_residence"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_lock(root, locked):
    changed = [name for name, expected in locked.items()
               if not (root / name).is_file() or digest(root / name) != expected]
    if changed:
        raise ValueError("historical artifact changed: " + ", ".join(changed))


def run(root, output, *, locked=None):
    locked = locked or {}
    verify_lock(root, locked)
    archive = json.loads((root / ARCHIVE).read_text(encoding="utf-8"))
    sources = json.loads((root / SOURCES).read_text(encoding="utf-8"))
    before = {q["query_id"]: q for q in archive["assertion_view_diagnostics"]["query_views"]}
    output.mkdir(parents=True, exist_ok=False)
    created_at = datetime.now(timezone.utc)
    queries, annotations, probes = [], [], []
    for scene in sources["scenes"]:
        sid = scene["scenario_id"]
        if sid not in SLOTS:
            continue
        records = [parse_assertion(json.dumps(r, ensure_ascii=False))
                   for r in archive["validated_assertion_records"][sid]]
        events = {e["event_id"]: e for e in scene["events"]}
        with AssertionStore() as store:
            sidecars = []
            for record in records:
                event = events[scene["trace"]["source_map"][record.episode_id]]
                instant = datetime.fromisoformat(event["recorded_at"])
                episode = Episode(episode_id=record.episode_id, user_id=record.user_id,
                    source_type="synthetic_dev", source_text=event["text"], recorded_at=instant, created_at=instant)
                with store.transaction():
                    store.add_episode(episode)
                    store.add_assertion(record)
                sidecars.append(annotate(record, episode, created_at=created_at))
            original_records = tuple(r.model_dump_json() for r in store.assertions(records[0].user_id))
            resolver = TemporalResolver(store, sidecars, single_valued_predicates=set(SLOTS.values()))
            for checkpoint in scene["checkpoints"]:
                for query in checkpoint["queries"]:
                    if query["query_type"] not in {"CURRENT_STATE", "HISTORICAL_STATE", "BITEMPORAL_STATE"}:
                        continue
                    known = datetime.fromisoformat(query["known_as_of"])
                    day = date.fromisoformat(query["valid_at"]) if query["valid_at"] else None
                    spec = TemporalRequest(user_id=records[0].user_id, subject="user", predicate=SLOTS[sid],
                        mode="strict_history" if day else "latest_known", known_as_of=known,
                        reference_at=None if day else known, valid_on=day,
                        evaluated_at=created_at, interpretation="reanalysis")
                    answer = resolver.resolve(spec)
                    visible = {r.assertion_id for r in store.assertions(records[0].user_id, known_at=known)}
                    if not set(answer.assertion_ids) <= visible:
                        raise ValueError("future evidence escaped the cutoff")
                    old = before[query["query_id"]]["answer"]
                    queries.append(dict(query_id=query["query_id"],
                        before={k: old[k] for k in ("status", "value", "role")},
                        after=answer.model_dump(mode="json"), future_reference_count=0))
            # Latest-known is not itself a dataset question in S6 after E2.
            for record in records:
                if record.memory.predicate != SLOTS[sid]:
                    continue
                answer = resolver.resolve(TemporalRequest(user_id=record.user_id, subject="user",
                    predicate=SLOTS[sid], mode="latest_known", known_as_of=record.known_at,
                    reference_at=record.known_at, evaluated_at=created_at, interpretation="reanalysis"))
                probes.append(dict(scenario_id=sid, after_episode=record.episode_id,
                                   answer=answer.model_dump(mode="json")))
            if tuple(r.model_dump_json() for r in store.assertions(records[0].user_id)) != original_records:
                raise ValueError("the resolver changed an assertion")
            if store.list_latest(records[0].user_id):
                raise ValueError("the sidecar unexpectedly wrote accepted facts")
            annotations.extend(item.model_dump(mode="json") for item in sidecars)
    verify_lock(root, locked)
    selected = {q["query_id"]: q["after"] for q in queries}
    checks = {
        "s2_current_state_uses_known_transition": selected["TM-S2-001-Q3"]["value"] == "上海",
        "s2_unobserved_april_gap_remains_unknown": selected["TM-S2-001-Q2"]["status"] == "unknown",
        "s2_explicit_transition_day_supported": selected["TM-S2-001-Q4"]["value"] == "上海",
        "s6_pre_late_evidence_unknown": selected["TM-S6-001-Q2"]["status"] == "unknown",
        "s6_late_evidence_bounded_history": selected["TM-S6-001-Q3"]["value"] == "上海",
        "s6_old_knowledge_stays_unknown": selected["TM-S6-001-Q4"]["status"] == "unknown",
        "s6_earlier_history_bounded_by_anchor": selected["TM-S6-001-Q5"]["value"] == "北京",
    }
    if not all(checks.values()):
        raise ValueError("temporal diagnostic failed: " + str(checks))
    new_files = ["src/temporal_memory/contracts/temporal.py", "src/temporal_memory/temporal/annotations.py",
                 "src/temporal_memory/temporal/semantics.py", "scripts/verify_temporal_semantics.py",
                 "tests/test_temporal_semantics.py"]
    report = dict(version="phase5-temporal-semantics-stage1-v1", created_at=created_at.isoformat(),
        formal_experiment=False, new_model_calls=0, api_cost=0, gold_read=False,
        evaluation_unit="saved_validated_assertions_not_new_model_outputs_or_baseline_scores",
        historical_files_verified=len(locked), source_inputs_sha256={n: digest(root / n) for n in (ARCHIVE, SOURCES)},
        implementation_sha256={n: digest(root / n) for n in new_files}, checks=checks,
        annotations=annotations, queries=queries, latest_known_probes=probes,
        limits=["Sidecar only: legacy writers, baseline queries and P4 are unchanged.",
            "Reanalysis with new rules does not recreate actual past system decisions.",
            "Narrow date constructions; no general fuzzy-time, correction or dependency engine.",
            "Unknown outside evidence coverage is not a negative fact or a termination.",
            "S2 April UNKNOWN intentionally refuses implicit continuity; old answers/gold remain unchanged."])
    with (output / "report.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--lock", help="Historical artifact hash lock")
    args = parser.parse_args()
    locked = json.loads((ROOT / args.lock).read_text(encoding="utf-8")) if args.lock else {}
    report = run(ROOT, ROOT / args.output, locked=locked)
    print(json.dumps({k: report[k] for k in ("version", "new_model_calls", "historical_files_verified", "checks")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
