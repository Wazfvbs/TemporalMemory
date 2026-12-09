"""Plan and replay a time-bounded LifeBench 2.0 window on the independent backend."""

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from temporal_memory_next.adapters.embedding import EmbeddingError
from temporal_memory_next.adapters.model import RequestBudgetExceeded
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.bootstrap import build_backend, live_backend_options
from temporal_memory_next.evaluation.lifebench import MODES, audit_lifebench_run, build_lifebench_plan
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.semantic.tasks import declares_keyword


ROOT = Path(__file__).resolve().parents[1]


def _save_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _save_audit(path, audit):
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(audit, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _replay_lock(output):
    # Keep one stable lock file. Closing the descriptor releases the OS lock,
    # including after a crash; unlinking it could let two processes lock different inodes.
    with (output / "replay.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("LifeBench replay directory is already in use") from exc
        yield


def _load_receipts(path):
    """Stream complete receipts; repair only an append interrupted at EOF."""
    if not path.exists():
        return
    with path.open("r+b") as handle:
        while line := handle.readline():
            if not line.strip() and line.endswith(b"\n"):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                if line.endswith(b"\n"):
                    raise
                handle.truncate(handle.tell() - len(line))
                break
            if not line.endswith(b"\n"):
                handle.write(b"\n")
            yield row


def _is_budget_exhausted(exc):
    pending = [exc]
    seen = set()
    while pending:
        cause = pending.pop()
        if cause is None or id(cause) in seen:
            continue
        seen.add(id(cause))
        if isinstance(cause, RequestBudgetExceeded) or (
            isinstance(cause, EmbeddingError) and str(cause) == "embedding_request_budget_exhausted"
        ):
            return True
        pending.extend((cause.__cause__, cause.__context__))
    return False


def _ask_for_replay(ask, request):
    if not declares_keyword(ask, "on_stage"):
        return ask(request)
    exhausted = None

    def observe(stage, status, artifacts, *, error=None, **kwargs):
        nonlocal exhausted
        if stage == "answer" and status == "failed":
            # StageRecorder emits this event inside its exception handler, before
            # compose_answer turns the failure into an ordinary fallback result.
            cause = sys.exception()
            if _is_budget_exhausted(cause):
                exhausted = (error, cause)

    result = ask(request, on_stage=observe)
    if exhausted is not None:
        error, cause = exhausted
        raise StageFailure(error) from cause
    return result


def _resume_progress(plan, output):
    completed_sequences = set()
    failures = Counter()
    database = output / "memory.sqlite3"
    has_database = database.is_file() and database.stat().st_size > 0
    for filename, op_kind, id_key in (("writes.jsonl", "write", "source_id"),
                                      ("predictions.jsonl", "ask", "question_id")):
        for receipt in _load_receipts(output / filename):
            seq = receipt.get("sequence") if isinstance(receipt, dict) else None
            if type(seq) is not int or not 1 <= seq <= len(plan["operations"]) or seq in completed_sequences:
                raise ValueError(f"Invalid receipt sequence in {filename}: {seq}")
            op = plan["operations"][seq - 1]
            if receipt.get("op") != op_kind or op["op"] != op_kind or receipt.get(id_key) != op[id_key]:
                raise ValueError(f"Receipt does not match plan at sequence {seq}")
            if op_kind == "write" and not has_database and receipt.get("result", {}).get("source_saved"):
                raise ValueError("Cannot resume saved writes without the original memory.sqlite3")
            completed_sequences.add(seq)
            if "error" in receipt:
                failures[op_kind] += 1
    return completed_sequences, failures


def replay(plan, backend, output, *, previous=None):
    """Execute only the online inputs, persisting each receipt before advancing."""
    session = "lifebench-" + plan["person"]
    write_path, query_path = output / "writes.jsonl", output / "predictions.jsonl"
    completed_sequences, failures = previous if previous is not None else (set(), Counter())
    budget_exhausted = False
    mode = "a" if previous is not None else "x"
    with (write_path.open(mode, encoding="utf-8", newline="\n") as writes,
          query_path.open(mode, encoding="utf-8", newline="\n") as predictions):
        for sequence, op in enumerate(plan["operations"], start=1):
            if sequence in completed_sequences:
                continue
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
                           "prior_write_failures": failures["write"]}
                execute, stream = backend["query"].ask, predictions
            else:
                raise ValueError(f"Unknown LifeBench operation: {op['op']}")
            receipt.update(op=op["op"], sequence=sequence)
            try:
                result = execute(request) if is_write else _ask_for_replay(execute, request)
            except StageFailure as exc:
                result = exc.result  # May contain durable progress from a partially committed write.
                budget_exhausted = _is_budget_exhausted(exc)
                if budget_exhausted:
                    print(f"Request budget exhausted at sequence {sequence} ({op['op']}).", file=sys.stderr)
                    if not (is_write and result is not None and (result.commits or result.deferred)):
                        break
                receipt["error"] = exc.error.model_dump(mode="json")
                failures[op["op"]] += 1
            if result is not None:
                receipt["result"] = result.model_dump(mode="json")
            stream.write(json.dumps(receipt, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            if budget_exhausted:
                break
    return sum(failures.values()), budget_exhausted


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--person-dir", type=Path, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--mode", choices=MODES, default="daily_overview")
    parser.add_argument("--output", type=Path, required=True, help="Run directory (new or empty unless resuming)")
    parser.add_argument("--resume", action="store_true", help="Continue this plan from its saved receipts")
    parser.add_argument("--no-persona-alias", action="store_true", help="Omit the initial self declaration")
    run = parser.add_mutually_exclusive_group()
    for action in ("dry-run", "mock", "live"):
        run.add_argument("--" + action, dest="action", action="store_const", const=action)
    parser.set_defaults(action="dry-run")
    parser.add_argument("--no-embedding", action="store_true", help="Use lexical retrieval in mock/live mode")
    parser.add_argument("--max-requests", type=int, help="Live chat HTTP attempt budget (required for live)")
    args = parser.parse_args(argv)
    if args.resume and args.action == "dry-run":
        parser.error("--resume requires --mock or --live and cannot be used with --dry-run")
    if args.action == "live" and (args.max_requests is None or args.max_requests < 1):
        parser.error("--live requires a positive --max-requests")
    if args.action != "live" and args.max_requests is not None:
        parser.error("--max-requests applies only to --live")

    try:
        return _run(args)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


def _run(args):
    output = args.output.resolve()
    plan, references = build_lifebench_plan(args.person_dir, args.start, args.end, args.mode,
                                            include_persona_alias=not args.no_persona_alias)
    inputs = ((output / "plan.json", plan), (output / "references.json", references))
    if args.resume:
        for path, expected in inputs:
            if not path.is_file():
                raise ValueError(f"--resume requires an existing {path.name}")
            saved = json.loads(path.read_bytes())
            # JSON booleans must not compare equal to numeric rubric scores (True == 1 in Python).
            if json.dumps(saved, ensure_ascii=False, sort_keys=True) != json.dumps(
                expected, ensure_ascii=False, sort_keys=True
            ):
                raise ValueError(f"Cannot resume: {path.name} does not match the requested run")
    else:
        output.mkdir(parents=True, exist_ok=True)
        if any(output.iterdir()):
            raise ValueError("Output directory is not empty; choose a new run directory or use --resume")

    with _replay_lock(output) if args.action != "dry-run" else nullcontext():
        if not args.resume:
            for path, value in inputs:
                _save_json(path, value)
        operations = plan["operations"]
        source_counts = Counter(op["source_kind"] for op in operations if op["op"] == "write")
        checkpoints = {op["known_as_of"] for op in operations if op["op"] == "ask"}
        print(json.dumps({"action": args.action, "mode": args.mode, "sources": sum(source_counts.values()),
                          "by_kind": dict(source_counts), "questions": len(references),
                          "checkpoints": len(checkpoints), "output": str(output)}, ensure_ascii=False))
        if args.action == "dry-run":
            return 0
        previous = _resume_progress(plan, output) if args.resume else None
        if args.action == "mock":
            from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter
            from temporal_memory_next.semantic.mock import MockSemanticAdapter

            options = {"semantic": MockSemanticAdapter(),
                       "embedding": None if args.no_embedding else DeterministicEmbeddingAdapter()}
        else:
            options = live_backend_options(output, args.max_requests, env_file=ROOT / ".env",
                                           no_embedding=args.no_embedding)
        backend = build_backend(output / "memory.sqlite3", **options)
        failures, exhausted = replay(plan, backend, output, previous=previous)
        with (output / "predictions.jsonl").open(encoding="utf-8") as rows:
            audit = audit_lifebench_run(plan, (json.loads(line) for line in rows if line.strip()), references)
        _save_audit(output / "audit.json", audit)
        return int(bool(exhausted or failures or any(q["issues"] for q in audit["questions"])))


if __name__ == "__main__":
    raise SystemExit(main())
