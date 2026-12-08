"""Produce offline A predictions and score sealed outputs in a separate invocation."""

import argparse
from pathlib import Path

from temporal_memory_next.evaluation.runner import run_comparison, score_comparison


ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "data/acceptance/next-v0.1-draft"
FIXTURES = ROOT / "data/fixtures/next-layered-v1"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--inputs", type=Path, default=INPUTS)
    run.add_argument("--fixtures", type=Path, default=FIXTURES)
    run.add_argument("--graphiti-version")
    score = sub.add_parser("score")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--inputs", type=Path, default=INPUTS)
    score.add_argument("--draft", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "run":
        report = run_comparison(args.inputs, args.fixtures, args.output, graphiti_version=args.graphiti_version)
        print(report["prefix_full"], report["files"])
        raise SystemExit(int(any(key != "PASS" for key in report["prefix_full"])))
    report = score_comparison(args.run, args.inputs, args.draft)
    print("Offline score reports:", ", ".join(report["scores"]))
