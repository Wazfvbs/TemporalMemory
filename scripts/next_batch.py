"""Import UTF-8 JSONL source messages or export a knowledge-bounded Next view."""

import argparse
from contextlib import nullcontext
from datetime import date, datetime
import json
from pathlib import Path
import sys

from temporal_memory_next.adapters.batch import SourceBatchClient
from temporal_memory_next.bootstrap import build_backend, build_runtime


def timestamp(raw):
    result = datetime.fromisoformat(raw)
    if result.utcoffset() is None:
        raise argparse.ArgumentTypeError("include the UTC offset in the cutoff")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path,
                        help="isolated Next workspace containing memory.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    read = commands.add_parser("export", help="export a view and the sources it references")
    read.add_argument("--session", required=True)
    read.add_argument("--known-as-of", required=True, type=timestamp)
    read.add_argument("--valid-on", type=date.fromisoformat)
    read.add_argument("--output", type=Path, help="new JSONL file (default: UTF-8 stdout)")
    write = commands.add_parser("import", help="import original sources using the offline Mock adapter")
    write.add_argument("--input", type=Path, help="source JSONL file (default: UTF-8 stdin)")
    args = parser.parse_args(argv)
    database = args.data_dir / "memory.sqlite3"
    if args.command == "export":
        if not database.is_file():
            parser.error("no Next database in the requested data directory")
        backend = build_backend(database)
        client = SourceBatchClient(write=backend["write"], browse=backend["browse"])
        lines = client.export_lines(args.session, known_as_of=args.known_as_of, valid_on=args.valid_on)
        content = ("\n".join(lines) + "\n").encode("utf-8")
        if args.output is None:
            sys.stdout.buffer.write(content)
        else:
            with args.output.open("xb") as handle:
                handle.write(content)
        return 0

    # Use the same execution owner as the server. Two supported clients cannot
    # race between checking an existing source and its immutable first write.
    source_stream = nullcontext(sys.stdin.buffer) if args.input is None else args.input.open("rb")
    with source_stream as handle:
        try:
            backend = build_runtime(database)
        except RuntimeError as exc:
            if str(exc) != "run_journal_already_owned":
                raise
            parser.exit(1, "Another Next writer owns this workspace. Close it before batch import.\n")
        try:
            client = SourceBatchClient(write=backend["write"], browse=backend["browse"], semantic_mode="mock")
            report = client.import_lines(handle)
        finally:
            backend["runs"].close()
        sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False) + "\n").encode("utf-8"))
        return int(any(status in report["counts"] for status in ("invalid_input", "source_conflict", "failed")))


if __name__ == "__main__":
    raise SystemExit(main())
