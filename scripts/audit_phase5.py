"""Independently audit the original evaluation ZIP without rewriting its contents."""

import argparse
import json
from pathlib import Path

from temporal_memory.evaluation.data import ArchiveDataset, audit_archive, strict_loads


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip")
    parser.add_argument("--extracted-root", type=Path)
    parser.add_argument("--source-lock", type=Path, default=ROOT / "experiments/data/source_lock.json")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/phase5/audit.json")
    args = parser.parse_args()
    protected = {args.archive.resolve(), args.source_lock.resolve()}
    if (args.output.resolve() in protected or args.output.resolve().is_relative_to((ROOT / "data").resolve())
            or (args.extracted_root and args.output.resolve().is_relative_to(args.extracted_root.resolve()))):
        parser.error("output must not overwrite source data or source lock")
    dataset = ArchiveDataset(args.archive)
    lock = strict_loads(args.source_lock.read_bytes()) if args.source_lock.is_file() else None
    report = audit_archive(dataset, source_lock=lock, extracted_root=args.extracted_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("audit_passed", "archive_sha256", "totals", "errors")}, ensure_ascii=False))
    return 0 if report["audit_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
