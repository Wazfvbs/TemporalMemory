"""Preview or explicitly prune eligible Next run receipts for one session."""

import argparse
from datetime import datetime
import json
from pathlib import Path

from temporal_memory_next.adapters.runs import SQLiteRunStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True, help="Next workspace containing memory.runs.sqlite3")
    parser.add_argument("--session", required=True)
    parser.add_argument("--before", type=datetime.fromisoformat, required=True)
    parser.add_argument("--apply", action="store_true", help="perform the deletion with exclusive ownership")
    args = parser.parse_args()
    path = args.data_dir / "memory.runs.sqlite3"
    if not path.is_file():
        parser.error("no existing independent run journal at the requested path")
    try:
        ids = SQLiteRunStore(path).prune(args.session, before=args.before, apply=args.apply)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps({"mode": "applied" if args.apply else "preview", "run_ids": ids,
                      "count": len(ids)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
