"""Import versioned synthetic sources into NEW workspaces; never call a model.

Scenario timestamps are fictional. Actual import, annotations and policy writes
use the real clock. The manifest records this distinction and all input hashes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from temporal_memory.contracts import Episode, MemoryFact, IngestRequest, SemanticAnalysis
from temporal_memory.contracts.inference import ExtractionEvidence
from temporal_memory.contracts.layered import LayeredAssertionRecord
from temporal_memory.contracts.updates import RelationAssessment
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.providers.config import load_settings
from temporal_memory.storage.state import StateStore

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEED = ROOT / "data/seeds/temporal-workspace-v3/sources.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def validated(model, data):
    return model.model_validate_json(json.dumps(data, ensure_ascii=False))


def build_database(path, sid, seed, imported_at):
    """Pure local fixture import through existing source/state/write boundaries."""
    if path.exists():
        raise ValueError("destination already exists; use a new workspace")
    config = load_settings(ROOT / "configs/assertion.runtime.v3.json")
    if seed["version"] not in {"temporal-workspace-v3", "temporal-workspace-v3.1"} or seed["synthetic"] is not True:
        raise ValueError("not the approved synthetic dataset")
    ids = [e["id"] for e in seed["sources"]]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate source id")
    outcomes, assertions = [], []
    with StateStore(path, clock=lambda: imported_at) as store:
        manager = StateMemoryManager(store, config.policy)
        for source in sorted(seed["sources"], key=lambda e: (e["recorded_at"], e["id"])):
            eid = "seed_v3_" + source["id"]
            episode = validated(Episode, dict(episode_id=eid, user_id=sid,
                source_type="synthetic_seed_" + seed["version"].rsplit("-", 1)[-1], source_text=source["text"],
                recorded_at=source["recorded_at"], created_at=source["recorded_at"]))
            if episode.recorded_at > imported_at:
                raise ValueError("scenario source knowledge time is in the future")
            for number, claim in enumerate(source["claims"], 1):
                key = f'{source["id"]}.{number}'
                fact = validated(MemoryFact, dict(fact_id="seed_v3_fact_" + key,
                    subject=claim["subject"], predicate=claim["predicate"], object=claim["object"],
                    modality=claim["modality"], condition=claim.get("condition"),
                    valid_from=claim.get("start"), valid_to=claim.get("end"),
                    source_episode_id=eid, recorded_at=source["recorded_at"], status="current"))
                evidence = ExtractionEvidence(evidence_text=claim["quote"],
                    start_expression=claim.get("start_expression"), end_expression=claim.get("end_expression"))
                raw = fact.model_dump(mode="json") | {"entity_type": claim.get("entity_type", "unknown"),
                    "fixture_version": seed["version"], "synthetic": True}
                if claim.get("target_date"):
                    raw["target_date"] = claim["target_date"]
                record = LayeredAssertionRecord(assertion_id="seed_v3_assertion_" + key,
                    episode_id=eid, user_id=sid, known_at=episode.recorded_at,
                    memory=fact, evidence=evidence, content_status="explicit",
                    polarity=claim.get("polarity", "affirmed"),
                    condition_scope="conditional" if fact.condition else "unconditional",
                    uncertainty_dimensions=("time",) if claim.get("uncertain_time") else (),
                    current_observation=claim.get("observation", False),
                    observation_evidence=claim["quote"] if claim.get("observation") else None,
                    observation_origin="source-rule-v1" if claim.get("observation") else "none",
                    observation_time=episode.recorded_at if claim.get("observation") else None,
                    raw_memory=raw)
                with store.transaction():
                    store.add_episode(episode)
                    store.add_assertion(record)
                # This is an authored fixture proposal, not a fabricated model trace.
                # Different slots/values may coexist; policy still decides single-value
                # conflicts, exact duplicates, corrections and plan cancellation.
                relations = tuple(RelationAssessment(fact_id=old.fact_id,
                    relation="equivalent" if (old.subject, old.predicate, old.object, old.modality, old.condition)
                        == (fact.subject, fact.predicate, fact.object, fact.modality, fact.condition)
                    else "contradictory" if fact.predicate in config.policy.single_valued_predicates
                        and (old.subject, old.predicate, old.modality, old.condition)
                        == (fact.subject, fact.predicate, fact.modality, fact.condition)
                        and old.object != fact.object
                    else "different") for old in store.list_latest(sid))
                analysis = SemanticAnalysis(intent=claim.get("intent", "assert"),
                    target_fact_id="seed_v3_fact_" + claim["target"] if claim.get("target") else None,
                    evidence_text=claim["quote"], relations=relations,
                    model_version="manual-synthetic-seed-" + seed["version"].rsplit("-", 1)[-1] + "-no-model")
                result = manager.ingest(IngestRequest(request_id="seed_v3_write_" + key,
                    episode=episode, candidate=fact, analysis=analysis, processed_at=imported_at,
                    extraction_evidence=evidence))
                outcomes.append({"source": source["id"], "assertion_id": record.assertion_id,
                    "action": result.event.action.value, "reason": result.event.reason})
                assertions.append(record.assertion_id)
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        checks = db.execute("PRAGMA integrity_check").fetchall()
        if [r[0] for r in checks] != ["ok"] or db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("database integrity failed")
    return {"source_count": len(ids), "assertion_count": len(assertions),
        "action_counts": dict(Counter(o["action"] for o in outcomes)), "outcomes": outcomes}


def backup(source, target):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as incoming:
        with sqlite3.connect(target) as outgoing:
            incoming.backup(outgoing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "runs/online-live")
    parser.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    parser.add_argument("--no-empty", action="store_true", help="Keep existing blank spaces; create only the new complex space")
    parser.add_argument("--copy", action="store_true", help="Create a clean test copy from the seed without renaming existing spaces or adding an empty space")
    args = parser.parse_args()
    if args.copy:
        args.no_empty = True
    directory = args.data_dir.resolve()
    ledger = directory / "runs.sqlite3"
    # Do not construct Ledger here: its startup handler interrupts unfinished runs.
    with sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("SELECT id FROM runs WHERE status IN ('queued','running')").fetchone():
            raise RuntimeError("wait for active runs before creating the archive")
        sessions = [json.loads(row[0]) for row in db.execute("SELECT payload FROM sessions")]
    stamp = datetime.now(timezone.utc)
    sid, empty_id = uuid4().hex, uuid4().hex
    archive = ROOT / "runs/archives" / (stamp.strftime("%Y%m%dT%H%M%SZ") + "-temporal-v3-" + sid[:8])
    archive.mkdir(parents=True, exist_ok=False)
    files = {}
    for path in sorted(directory.glob("*.sqlite3")):
        target = archive / path.name
        backup(path, target)
        files[path.name] = {"archive_sha256": digest(target), "original_sha256": digest(path)}
    seed = json.loads(args.seed.read_text(encoding="utf-8"))
    result = build_database(archive / "new-workspace.sqlite3", sid, seed, stamp)
    version = seed["version"].rsplit("-", 1)[-1]
    title = f"复杂查询测试空间 {version} · 时间演化（合成预置）"
    if args.copy:
        title = f"V{version.removeprefix('v')} 测试副本 · {stamp.astimezone():%m-%d %H:%M} · {sid[:6]}"
    new_sessions = [dict(id=sid, title=title, mode="live", created_at=stamp.isoformat(), protocol="online-v1")]
    if not args.no_empty:
        with StateStore(archive / "empty-workspace.sqlite3"):
            pass
        new_sessions.append(dict(id=empty_id, title=f"空白插入测试空间 {version}",
            mode="live", created_at=stamp.isoformat(), protocol="online-v1"))
    manifest = {"version": seed["version"], "actual_imported_at": stamp.isoformat(),
        "scenario_clock": seed["clock_semantics"], "real_api_calls": 0,
        "seed_path": str(args.seed.resolve()), "seed_sha256": digest(args.seed),
        "archive_files": files, "previous_sessions": sessions, "new_sessions": new_sessions,
        "annotation_time": "actual_imported_at; historical views use reanalysis", **result}
    (archive / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    # Recheck input data; do not archive-label a workspace changed during the build.
    if any(digest(directory / name) != info["original_sha256"] for name, info in files.items()):
        raise RuntimeError("source databases changed; staged import retained but not published")
    databases = [("new-workspace.sqlite3", sid)]
    if not args.no_empty:
        databases.append(("empty-workspace.sqlite3", empty_id))
    for name, target_id in databases:
        destination = directory / (target_id + ".sqlite3")
        if destination.exists():
            raise RuntimeError("new session already exists")
        backup(archive / name, destination)
    with sqlite3.connect(ledger) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT id FROM runs WHERE status IN ('queued','running')").fetchone():
            raise RuntimeError("active run appeared; new databases retained but not registered")
        for old in sessions:
            prefixes = ("复杂查询测试空间",) if args.no_empty else ("复杂查询测试空间", "空白插入测试空间")
            if not args.copy and old["title"].startswith(prefixes):
                renamed = dict(old, title="归档 · " + old["title"])
                db.execute("UPDATE sessions SET payload=? WHERE id=?", (json.dumps(renamed, ensure_ascii=False), old["id"]))
        for session in new_sessions:
            db.execute("INSERT INTO sessions VALUES (?,?)", (session["id"], json.dumps(session, ensure_ascii=False)))
    manifest["published"] = True
    (archive / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"archive": str(archive), "sessions": new_sessions,
        "source_count": result["source_count"], "assertion_count": result["assertion_count"],
        "action_counts": result["action_counts"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
