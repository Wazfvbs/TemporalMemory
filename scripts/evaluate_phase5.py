"""Offline inputs/probe/scorer only. No paid model or baseline adapter is wired."""

import argparse
import json
from pathlib import Path

from temporal_memory.evaluation.data import ArchiveDataset, strict_loads
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.runner import QueryPrediction, UnsupportedAdapter, run_queries
from temporal_memory.evaluation.scoring import score_queries


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["inputs", "probe", "score"])
    parser.add_argument("--archive", type=Path, default=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip")
    parser.add_argument("--split", choices=["dev", "validation", "test"], default="dev")
    parser.add_argument("--limit-scenarios", type=int, default=7)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--source-lock", type=Path, default=ROOT / "experiments/data/source_lock.json")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/phase5/framework-report.json")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json":
        parser.error("output must use .json; companion records use .jsonl")
    if not 1 <= args.limit_scenarios <= 10:
        parser.error("limit-scenarios must be between 1 and 10")
    if args.operation == "probe" and args.split != "dev":
        parser.error("plumbing probe is restricted to dev")
    protected = {path.resolve() for path in (args.archive, args.source_lock, args.predictions, args.reviews) if path}
    output_jsonl = args.output.with_suffix(".jsonl")
    raw_root = (ROOT / "data").resolve()
    if (args.output.resolve() in protected or output_jsonl.resolve() in protected
            or args.output.resolve().is_relative_to(raw_root) or output_jsonl.resolve().is_relative_to(raw_root)):
        parser.error("output must not overwrite source data or inputs")
    dataset = ArchiveDataset(args.archive)
    lock = strict_loads(args.source_lock.read_bytes())
    if dataset.sha256 != lock["archive_sha256"]:
        parser.error("archive differs from pinned source; audit it first")
    if args.operation == "score":
        if args.predictions is None:
            parser.error("score requires predictions JSONL")
        predictions = tuple(QueryPrediction.model_validate_json(line) for line in args.predictions.read_text(encoding="utf-8").splitlines() if line.strip())
        reviews = strict_loads(args.reviews.read_bytes()) if args.reviews else None
        report = score_queries(dataset, args.split, predictions, reviews=reviews)
    else:
        # Only blind data are decompressed/parsed on the runner side.
        scenarios = dataset.rows("blind", args.split)
        if args.operation == "probe":
            # Deterministic category round-robin uses no expected answers.
            grouped = [[row for row in scenarios if row["category"] == f"S{category}"] for category in range(1, 8)]
            scenarios = tuple(group[position] for position in range(max(map(len, grouped), default=0))
                              for group in grouped if position < len(group))[:args.limit_scenarios]
        cases = tuple(case for row in scenarios for case in requests_from_scenario(row))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.operation == "inputs":
            payloads = [{"query_id": case.query_id, "model_input": case.model_input()[0].model_dump(mode="json"),
                         "citation_map": case.model_input()[1]} for case in cases]
        else:
            payloads = [item.model_dump(mode="json") for item in run_queries(cases, UnsupportedAdapter())]
        output_jsonl.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in payloads), encoding="utf-8")
        report = {"archive_sha256": dataset.sha256, "split": args.split, "query_count": len(cases),
                  "scenario_count": len(scenarios), "operation": args.operation,
                  "execution_mode": "plumbing_probe_not_a_baseline" if args.operation == "probe" else "blind_input_export",
                  "output_jsonl": str(output_jsonl), "paid_api_calls": 0, "formal_experiment": False}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(args.output), "operation": args.operation, "formal_experiment": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
