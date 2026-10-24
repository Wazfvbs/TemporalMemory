"""Read a state-v1 SQLite store or replay a frozen state-graph-v1 artifact."""

import argparse
import json
from pathlib import Path

from temporal_memory.contracts.state_graph import StateGraphQuery, StateGraphSnapshot, StateGraphAnswer
from temporal_memory.graph.state import StateGraphService
from temporal_memory.providers.config import load_settings
from temporal_memory.reasoning.state_paths import graph_payload, validate_answer
from temporal_memory.storage.state import StateStore


def run(*, db=None, request=None, saved=None, config="configs/assertion.runtime.v3.json"):
    if saved is not None:
        if db is not None or request is not None:
            raise ValueError("saved graph replay cannot be combined with database query")
        raw = json.loads(Path(saved).read_text(encoding="utf-8"))
        snapshot = StateGraphSnapshot.model_validate_json(json.dumps(raw["snapshot"], ensure_ascii=False))
        answer = StateGraphAnswer.model_validate_json(json.dumps(raw["answer"], ensure_ascii=False))
        validate_answer(snapshot, answer)
    else:
        if db is None or request is None:
            raise ValueError("database query requires both --db and --request")
        raw = json.loads(Path(request).read_text(encoding="utf-8"))
        with StateStore(db, read_only=True) as store:
            query = StateGraphQuery.model_validate_json(json.dumps(
                {"evaluated_at": store.now().isoformat()} | raw, ensure_ascii=False))
            snapshot, answer = StateGraphService(store, load_settings(config).policy).query(query)
    return dict(version="state-graph-run-v1", new_model_calls=0,
                snapshot=graph_payload(snapshot), answer=graph_payload(answer))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--db")
    mode.add_argument("--saved")
    parser.add_argument("--request")
    parser.add_argument("--config", default="configs/assertion.runtime.v3.json")
    parser.add_argument("--output", help="New file only; otherwise print the full result")
    args = parser.parse_args()
    result = run(db=args.db, request=args.request, saved=args.saved, config=args.config)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with Path(args.output).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        print(json.dumps(dict(status=result["answer"]["status"], new_model_calls=0)))
    else:
        print(text)


if __name__ == "__main__":
    main()
