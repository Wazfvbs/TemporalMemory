"""Execute two independent fixture replays, or inspect their saved results against a draft."""

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="execute with no expected annotations")
    run.add_argument("--inputs", type=Path, default=ROOT / "data/acceptance/next-v0.1-draft")
    run.add_argument("--fixtures", type=Path, default=ROOT / "data/fixtures/next-layered-v1")
    run.add_argument("--output", type=Path, required=True, help="new run directory")
    score = commands.add_parser("diagnose", help="compare a saved run to unapproved draft annotations")
    score.add_argument("--run", type=Path, required=True)
    score.add_argument("--draft", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "run":
        from temporal_memory_next.evaluation.layered_replay import run_layered_replay
        report = run_layered_replay(args.inputs, args.fixtures, args.output)
        print(json.dumps({k: v for k, v in report.items() if k != "checks"}, ensure_ascii=False, indent=2))
        return int(report["consistency"].get("PASS", 0) != report["questions"]
                   or any(w["execution"] != "COMPLETED" for w in report["write_executions"]))
    from temporal_memory_next.evaluation.layered_diagnosis import diagnose_layered
    report = diagnose_layered(args.run, args.draft)
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
