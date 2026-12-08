"""Plan and replay a time-bounded LifeBench 2.0 window on the independent backend."""

import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path

from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.bootstrap import build_backend, live_backend_options
from temporal_memory_next.evaluation.lifebench import MODES, audit_lifebench_run, build_lifebench_plan
from temporal_memory_next.memory.models import SourceMessage


ROOT = Path(__file__).resolve().parents[1]


def _save_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def replay(plan, backend, output):
    """Execute only the online inputs, persisting each receipt before advancing."""
    session = "lifebench-" + plan["person"]
    write_failures = query_failures = 0
    with ((output / "writes.jsonl").open("x", encoding="utf-8", newline="\n") as writes,
          (output / "predictions.jsonl").open("x", encoding="utf-8", newline="\n") as predictions):
        for sequence, op in enumerate(plan["operations"], start=1):
            is_write = op["op"] == "write"
            if is_write:
                request = SourceMessage(session_id=session, source_id=op["source_id"], text=op["text"],
                                        known_at=datetime.fromisoformat(op["known_at"]),
                                        message_at=datetime.fromisoformat(op["message_at"]))
                receipt = {"source_id": op["source_id"], "source_kind": op["source_kind"]}
                execute, stream = backend["write"].remember, writes
            elif op["op"] == "ask":
                request = QueryRequest(session_id=session, question=op["question"],
                                       reference_at=datetime.fromisoformat(op["reference_at"]),
                                       known_as_of=datetime.fromisoformat(op["known_as_of"]))
                receipt = {"question_id": op["question_id"], "known_as_of": op["known_as_of"],
                           "prior_write_failures": write_failures}
                execute, stream = backend["query"].ask, predictions
            else:
                raise ValueError(f"Unknown LifeBench operation: {op['op']}")
            receipt.update(op=op["op"], sequence=sequence)
            try:
                result = execute(request)
            except StageFailure as exc:
                receipt["error"] = exc.error.model_dump(mode="json")
                result = exc.result  # May contain durable progress from a partially committed write.
                if is_write:
                    write_failures += 1
                else:
                    query_failures += 1
            if result is not None:
                receipt["result"] = result.model_dump(mode="json")
            stream.write(json.dumps(receipt, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
    return write_failures + query_failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--person-dir", type=Path, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--mode", choices=MODES, default="daily_overview")
    parser.add_argument("--output", type=Path, required=True, help="New or empty run directory")
    parser.add_argument("--no-persona-alias", action="store_true", help="Omit the initial self declaration")
    run = parser.add_mutually_exclusive_group()
    for action in ("dry-run", "mock", "live"):
        run.add_argument("--" + action, dest="action", action="store_const", const=action)
    parser.set_defaults(action="dry-run")
    parser.add_argument("--no-embedding", action="store_true", help="Use lexical retrieval in mock/live mode")
    parser.add_argument("--max-requests", type=int, help="Live chat HTTP attempt budget (required for live)")
    args = parser.parse_args(argv)
    if args.action == "live" and (args.max_requests is None or args.max_requests < 1):
        parser.error("--live requires a positive --max-requests")
    if args.action != "live" and args.max_requests is not None:
        parser.error("--max-requests applies only to --live")

    output = args.output.resolve()
    try:
        plan, references = build_lifebench_plan(args.person_dir, args.start, args.end, args.mode,
                                                include_persona_alias=not args.no_persona_alias)
        output.mkdir(parents=True, exist_ok=True)
        if any(output.iterdir()):
            parser.error("Output directory is not empty; choose a new run directory")
        _save_json(output / "plan.json", plan)
        _save_json(output / "references.json", references)
        operations = plan["operations"]
        source_counts = Counter(op["source_kind"] for op in operations if op["op"] == "write")
        checkpoints = {op["known_as_of"] for op in operations if op["op"] == "ask"}
        print(json.dumps({"action": args.action, "mode": args.mode, "sources": sum(source_counts.values()),
                          "by_kind": dict(source_counts), "questions": len(references),
                          "checkpoints": len(checkpoints), "output": str(output)}, ensure_ascii=False))
        if args.action == "dry-run":
            return 0

        if args.action == "mock":
            from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter
            from temporal_memory_next.semantic.mock import MockSemanticAdapter

            options = {"semantic": MockSemanticAdapter(),
                       "embedding": None if args.no_embedding else DeterministicEmbeddingAdapter()}
        else:
            options = live_backend_options(output, args.max_requests, env_file=ROOT / ".env",
                                           no_embedding=args.no_embedding)
        backend = build_backend(output / "memory.sqlite3", **options)
        failures = replay(plan, backend, output)
        with (output / "predictions.jsonl").open(encoding="utf-8") as rows:
            audit = audit_lifebench_run(plan, (json.loads(line) for line in rows), references)
        _save_json(output / "audit.json", audit)
        return int(bool(failures or any(q["issues"] for q in audit["questions"])))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
