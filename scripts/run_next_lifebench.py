"""Plan and replay a time-bounded LifeBench 2.0 window on the independent backend."""

import argparse
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime
import json
import os
from pathlib import Path
from shutil import copyfile
import sqlite3
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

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
def _replay_lock(output, *, read_only=False):
    # Keep one stable lock file. Closing the descriptor releases the OS lock,
    # including after a crash; unlinking it could let two processes lock different inodes.
    with (output / "replay.lock").open("rb" if read_only else "a+b") as handle:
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


def _copy_source_receipts(path, destination):
    # A damaged historical journal is grounds to reject the import. Only the
    # destination of a normal --resume may repair an interrupted final append.
    with path.open("rb") as handle, destination.open("xb") as snapshot:
        for line in handle:
            snapshot.write(line)
            if line.strip():
                yield json.loads(line)


def _resume_progress(plan, output, *, copy_writes_to=None):
    completed_sequences = set()
    failed_write_sequences = set()
    failures = Counter()
    database = output / "memory.sqlite3"
    has_database = database.is_file() and database.stat().st_size > 0
    journals = [("writes.jsonl", "write", "source_id")]
    if copy_writes_to is None:
        journals.append(("predictions.jsonl", "ask", "question_id"))
    for filename, op_kind, id_key in journals:
        path = output / filename
        rows = _load_receipts(path) if copy_writes_to is None else _copy_source_receipts(path, copy_writes_to)
        with closing(rows):
            for receipt in rows:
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
                    if op_kind == "write":
                        failed_write_sequences.add(seq)
    if copy_writes_to is not None:
        expected = {seq for seq, op in enumerate(plan["operations"], 1) if op["op"] == "write"}
        if completed_sequences != expected:
            raise ValueError("Source writes.jsonl does not cover every planned write")
    return completed_sequences, failures, failed_write_sequences


def _durable_source_ids(database, session_id):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        rows = db.execute("""SELECT v.source_ids_json FROM versions v
            JOIN memories m ON m.memory_id=v.memory_id WHERE m.session_id=?""", (session_id,))
        durable = {source_id for (encoded,) in rows for source_id in json.loads(encoded)}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clarifications'").fetchone():
            rows = db.execute("SELECT source_id FROM clarifications WHERE session_id=?", (session_id,))
            durable.update(source_id for (source_id,) in rows)
        return durable


def _remove_empty_write_receipts(staging, session_id, progress):
    """Filter the validated private journal; keep receipt-only and database-only progress."""
    durable = _durable_source_ids(staging / "memory.sqlite3", session_id)
    ledger = staging / "writes.jsonl"
    filtered = staging / "retained-writes.jsonl"
    backfill_sequences = set()
    with ledger.open("rb") as source, filtered.open("xb") as retained:
        needs_newline = False
        for line in source:
            if line.strip():
                receipt = json.loads(line)
                result = receipt.get("result") or {}
                if (receipt["source_id"] not in durable and not result.get("commits") and not result.get("deferred")
                        and not any(p.get("status") == "already_supported"
                                    for p in result.get("proposal_progress") or ())):
                    backfill_sequences.add(receipt["sequence"])
                    continue
            retained.write(line)
            needs_newline = not line.endswith(b"\n")
        if backfill_sequences and needs_newline:
            retained.write(b"\n")
    filtered.replace(ledger)
    completed, failures, failed_writes = progress
    completed.difference_update(backfill_sequences)
    failed_writes.difference_update(backfill_sequences)
    failures["write"] = len(failed_writes)


def replay(plan, backend, output, *, previous=None, queries_only=False):
    """Execute only the online inputs, persisting each receipt before advancing."""
    session = "lifebench-" + plan["person"]
    write_path, query_path = output / "writes.jsonl", output / "predictions.jsonl"
    progress = previous if previous is not None else (set(), Counter(), set())
    completed_sequences, failures, failed_write_sequences = progress
    inherited_failures = sum(failures.values()) if queries_only else 0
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
                           "prior_write_failures": sum(seq < sequence for seq in failed_write_sequences)}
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
                if is_write:
                    failed_write_sequences.add(sequence)
            if result is not None:
                receipt["result"] = result.model_dump(mode="json")
            stream.write(json.dumps(receipt, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            if budget_exhausted:
                break
    return sum(failures.values()) - inherited_failures, budget_exhausted


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--person-dir", type=Path, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--mode", choices=MODES, default="daily_overview")
    parser.add_argument("--output", type=Path, required=True, help="Run directory (new or empty unless resuming)")
    parser.add_argument("--resume", action="store_true", help="Continue this plan from its saved receipts")
    parser.add_argument("--queries-only-from", type=Path, metavar="RUN_DIR",
                        help="Snapshot a completed write run and replay only its queries in a new directory")
    parser.add_argument("--backfill-empty-writes", action="store_true",
                        help="Replay writes without durable progress in the private query snapshot")
    parser.add_argument("--no-persona-alias", action="store_true", help="Omit the initial self declaration")
    run = parser.add_mutually_exclusive_group()
    for action in ("dry-run", "mock", "live"):
        run.add_argument("--" + action, dest="action", action="store_const", const=action)
    parser.set_defaults(action="dry-run")
    parser.add_argument("--no-embedding", action="store_true", help="Use lexical retrieval in mock/live mode")
    parser.add_argument("--max-requests", type=int, help="Live chat HTTP attempt budget (required for live)")
    args = parser.parse_args(argv)
    if args.backfill_empty_writes and args.queries_only_from is None:
        parser.error("--backfill-empty-writes requires --queries-only-from")
    if args.queries_only_from is not None and (args.resume or args.action == "dry-run"):
        parser.error("--queries-only-from requires --mock or --live and cannot be used with --resume or --dry-run")
    if args.resume and args.action == "dry-run":
        parser.error("--resume requires --mock or --live and cannot be used with --dry-run")
    if args.action == "live" and (args.max_requests is None or args.max_requests < 1):
        parser.error("--live requires a positive --max-requests")
    if args.action != "live" and args.max_requests is not None:
        parser.error("--max-requests applies only to --live")

    try:
        return _run(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")


def _check_inputs(directory, inputs):
    for filename, expected in inputs:
        path = directory / filename
        if not path.is_file():
            raise ValueError(f"Missing {path}")
        saved = json.loads(path.read_bytes())
        # Comparing serialized JSON distinguishes booleans from numeric rubric scores.
        if json.dumps(saved, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError(f"{path} does not match the requested run")


def _backup_database(source, destination):
    # An immutable reader never creates -wal / -shm in the historical directory.
    # It ignores journals, so recover any uncheckpointed transactions in a private
    # copy first. The source run's replay lock protects its files during staging.
    journals = [p for suffix in ("-wal", "-journal")
                if (p := source.with_name(source.name + suffix)).is_file() and p.stat().st_size]
    with ExitStack() as stack:
        if journals:
            staging = Path(stack.enter_context(TemporaryDirectory(dir=destination.parent)))
            for path in [source, *journals]:
                copyfile(path, staging / path.name)
            reader = sqlite3.connect(staging / source.name)
        else:
            reader = sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)
        with closing(reader), closing(sqlite3.connect(destination)) as writer:
            reader.backup(writer)


@contextmanager
def _prepare_run(args, output, plan, references):
    inputs = (("plan.json", plan), ("references.json", references))
    source = args.queries_only_from.resolve() if args.queries_only_from is not None else None
    previous = None
    with ExitStack() as locks:
        with ExitStack() as historical_read:
            if args.resume:
                _check_inputs(output, inputs)
            elif output.exists() and any(output.iterdir()):
                raise ValueError("Output directory is not empty; choose a new run directory or use --resume")
            if source is not None:
                if output.is_relative_to(source):
                    raise ValueError("Choose an independent output directory outside the source run")
                if (source / "replay.lock").exists():
                    historical_read.enter_context(_replay_lock(source, read_only=True))
                _check_inputs(source, inputs)
                for name in ("memory.sqlite3", "writes.jsonl"):
                    if not (source / name).is_file():
                        raise ValueError(f"Missing {source / name}")
                # Only publish complete snapshots. Receipt validation reads the exact
                # bytes copied to the new journal, without parsing a large ledger twice.
                output.parent.mkdir(parents=True, exist_ok=True)
                staging = Path(historical_read.enter_context(TemporaryDirectory(dir=output.parent)))
                previous = _resume_progress(plan, source, copy_writes_to=staging / "writes.jsonl")
                for name in ("memory.sqlite3", "memory.vectors.sqlite3"):
                    if (source / name).is_file():
                        _backup_database(source / name, staging / name)
                if args.backfill_empty_writes:
                    _remove_empty_write_receipts(staging, "lifebench-" + plan["person"], previous)
            if not args.resume:
                output.mkdir(parents=True, exist_ok=True)
            if args.action != "dry-run":
                locks.enter_context(_replay_lock(output))
            if args.resume:
                previous = _resume_progress(plan, output)
            else:
                if source is not None:
                    if any(path.name != "replay.lock" for path in output.iterdir()):
                        raise ValueError("Output directory is not empty")
                    for path in staging.iterdir():
                        path.replace(output / path.name)
                for name, value in inputs:
                    _save_json(output / name, value)
        yield previous


def _run(args):
    output = args.output.resolve()
    plan, references = build_lifebench_plan(args.person_dir, args.start, args.end, args.mode,
                                            include_persona_alias=not args.no_persona_alias)
    with _prepare_run(args, output, plan, references) as previous:
        operations = plan["operations"]
        source_counts = Counter(op["source_kind"] for op in operations if op["op"] == "write")
        checkpoints = {op["known_as_of"] for op in operations if op["op"] == "ask"}
        summary = {"action": args.action, "mode": args.mode, "sources": sum(source_counts.values()),
                   "by_kind": dict(source_counts), "questions": len(references),
                   "checkpoints": len(checkpoints), "output": str(output)}
        if args.backfill_empty_writes:
            completed, _, _ = previous
            summary["backfill_writes"] = summary["sources"] - len(completed)
        print(json.dumps(summary, ensure_ascii=False))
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
        failures, exhausted = replay(plan, backend, output, previous=previous,
                                    queries_only=args.queries_only_from is not None)
        with (output / "predictions.jsonl").open(encoding="utf-8") as rows:
            audit = audit_lifebench_run(plan, (json.loads(line) for line in rows if line.strip()), references)
        _save_audit(output / "audit.json", audit)
        return int(bool(exhausted or failures or any(q["issues"] for q in audit["questions"])))


if __name__ == "__main__":
    raise SystemExit(main())
