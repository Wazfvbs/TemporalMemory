"""Export evidence from an existing memory database, without model calls."""

from __future__ import annotations

import argparse
from datetime import date, datetime
from pathlib import Path

from temporal_memory.contracts.graph import GraphConfig, PathQuery
from temporal_memory.graph import GraphProjector
from temporal_memory.graph.visualization import export_html
from temporal_memory.reasoning import EvidenceReasoner
from temporal_memory.storage import SQLiteStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--user", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--target")
    parser.add_argument("--mode", choices=["latest", "date", "history"], default="latest")
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--known-at", type=datetime.fromisoformat)
    parser.add_argument("--config", type=Path, help="Optional explicit alias GraphConfig JSON")
    parser.add_argument("--condition", action="append", default=[], help="Explicitly satisfied condition label")
    parser.add_argument("--predicate", action="append", default=[])
    parser.add_argument("--max-hops", type=int, choices=[1, 2], default=2)
    parser.add_argument("--directed", action="store_true", help="Only traverse original fact directions")
    parser.add_argument("--certain-only", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("runs/phase4-export/graph.html"))
    args = parser.parse_args()
    if args.output.suffix.lower() != ".html":
        parser.error("output must use the .html extension")
    if not args.database.is_file():
        parser.error("database must be an existing SQLite file")
    try:
        config = GraphConfig.model_validate_json(args.config.read_bytes()) if args.config else GraphConfig()
        query = PathQuery(
            start=args.start, target=args.target, mode=args.mode, day=args.day, max_hops=args.max_hops,
            bidirectional=not args.directed, include_uncertain=not args.certain_only,
            satisfied_conditions=frozenset(args.condition), predicates=frozenset(args.predicate),
        )
        if args.known_at is not None and (args.known_at.tzinfo is None or args.known_at.utcoffset() is None):
            parser.error("known-at must include a timezone")
        # Output must never overwrite the source database or alias configuration.
        protected = {args.database.resolve()}
        if args.config:
            protected.add(args.config.resolve())
        if args.output.resolve() in protected or args.output.with_suffix(".json").resolve() in protected:
            parser.error("output must not overwrite input files")
        with SQLiteStore(args.database, read_only=True) as store:
            snapshot = GraphProjector(store, config).refresh(args.user, known_at=args.known_at)
        answer = EvidenceReasoner(snapshot).query(query)
        export_html(snapshot, args.output, answer=answer)
        args.output.with_suffix(".json").write_text(answer.model_dump_json(indent=2), encoding="utf-8")
    except ValueError:
        parser.error("invalid graph query or configuration; see docs/PHASE4_GRAPH.md")
    print(str(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
