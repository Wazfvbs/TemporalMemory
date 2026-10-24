"""Offline graph/main-state comparison using preserved real assertions only."""

import argparse
import importlib.util
import json
from hashlib import sha256
from pathlib import Path

from temporal_memory.contracts.state_graph import StateGraphQuery, StateGraphSnapshot, StateGraphAnswer
from temporal_memory.graph.state import StateGraphService
from temporal_memory.providers.config import load_settings
from temporal_memory.reasoning.state_paths import graph_payload, validate_answer
from temporal_memory.storage.state import StateStore


ROOT = Path(__file__).resolve().parents[1]


def run(root, output):
    spec = importlib.util.spec_from_file_location("stage2_saved_replay", root / "scripts/verify_state_integration.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    output.mkdir(parents=True, exist_ok=False)
    base = replay.run(root, output / "state-replay")
    config = load_settings(root / "configs/assertion.runtime.v3.json")
    queries, probes = [], []
    cases = [(r, queries, r["query_id"].split("-Q")[0]) for r in base["queries"]]
    cases += [(r, probes, r["scenario_id"]) for r in base["per_event_probes"]]
    for entry, destination, sid in cases:
        decision = entry["decision"]
        expected = decision["resolution"]
        raw = expected["request"]
        fields = {k: v for k, v in raw.items() if k not in {"subject", "predicate", "condition"}}
        fields.update(start=raw["subject"], predicates=[raw["predicate"]],
                      assertion_budget=decision["evidence_budget"], context_char_budget=decision["context_char_budget"])
        query = StateGraphQuery.model_validate_json(json.dumps(fields, ensure_ascii=False))
        db = output / "state-replay" / (sid + ".sqlite3")
        with StateStore(db, read_only=True) as store:
            snapshot, answer = StateGraphService(store, config.policy).query(query)
            if len(snapshot.resolutions) != 1 or snapshot.resolutions[0].model_dump(mode="json") != expected:
                raise ValueError("graph eligibility differs from the saved main state resolution")
            visible = {i.record.assertion_id for i in snapshot.inputs}
            if any(not set(p.assertion_ids) <= visible for p in answer.paths):
                raise ValueError("graph answer references unavailable evidence")
        validate_answer(snapshot, answer)  # no database needed for the frozen replay
        if expected["status"] == "supported":
            if {e.object for e in snapshot.edges} != {expected["value"]}:
                raise ValueError("selected graph value differs from main state")
        if query.mode == "strict_history" and expected["status"] != "supported":
            if any(p.status == "supported" for p in answer.paths):
                raise ValueError("unknown historical state became a supported graph path")
        identity = entry.get("query_id", decision["decision_id"])
        artifact = dict(version="state-graph-run-v1", new_model_calls=0,
            snapshot=graph_payload(snapshot), answer=graph_payload(answer))
        with (output / (identity + ".json")).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n")
        persisted = json.loads((output / (identity + ".json")).read_text(encoding="utf-8"))
        restored = StateGraphSnapshot.model_validate_json(json.dumps(persisted["snapshot"], ensure_ascii=False))
        restored_answer = StateGraphAnswer.model_validate_json(json.dumps(persisted["answer"], ensure_ascii=False))
        validate_answer(restored, restored_answer)
        if restored != snapshot or restored_answer != answer:
            raise ValueError("persisted graph differs from its original inputs or result")
        destination.append(dict(id=identity, scenario_id=sid, main_state_status=expected["status"],
            main_state_value=expected["value"], state_resolution_equal=True,
            graph_values=[e.object for e in snapshot.edges], graph_answer=answer.model_dump(mode="json"),
            input_assertion_ids=sorted(visible), frozen_replay_verified=True, future_references=0))
    files = ["src/temporal_memory/contracts/state_graph.py", "src/temporal_memory/graph/state.py",
             "src/temporal_memory/reasoning/state_paths.py", "scripts/query_state_graph.py",
             "scripts/verify_state_graph.py", "tests/test_state_graph.py"]
    report = dict(version="phase5-temporal-graph-stage3-v2", new_model_calls=0, formal_experiment=False,
        source_sha256=base["source_sha256"], queries=queries, per_event_probes=probes,
        implementation_sha256={p: sha256((root / p).read_bytes()).hexdigest() for p in files},
        artifact_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(output.glob("*.json"))},
        limits=["Saved extraction outputs, not new model runs or new baseline scores.",
                "Latest state eligibility is separate from simultaneous real-world validity.",
                "Audit snapshots contain full inputs; only budgeted path references are answer context.",
                "Multi-valued claims have direct time support only; no new membership continuity rule."])
    with (output / "report.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = run(ROOT, ROOT / args.output)
    print(json.dumps(dict(queries=len(report["queries"]), probes=len(report["per_event_probes"]), new_model_calls=0)))


if __name__ == "__main__":
    main()
