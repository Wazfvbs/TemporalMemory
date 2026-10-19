"""Read-only state query or exact decision replay; never modifies an old DB."""

import argparse
import json
from pathlib import Path

from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.providers.config import load_settings
from temporal_memory.storage.state import StateStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--config", default="configs/assertion.runtime.v3.json")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--request", help="TemporalRequest JSON, with explicit interpretation and evaluation time")
    choice.add_argument("--decision", help="Replay a stored state decision ID with its frozen inputs")
    args = parser.parse_args()
    with StateStore(args.db, read_only=True) as store:
        if args.decision:
            decision = store.get_decision(args.decision)
            if decision is None:
                raise ValueError("unknown state decision ID")
            answer = store.replay_decision(decision)
        else:
            manager = StateMemoryManager(store, load_settings(args.config).policy)
            fields = {"evaluated_at": store.now().isoformat()} | json.loads(Path(args.request).read_bytes())
            answer = manager.preview_state(TemporalRequest.model_validate_json(json.dumps(fields, ensure_ascii=False)))
        print(json.dumps(answer.model_dump(mode="json"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
