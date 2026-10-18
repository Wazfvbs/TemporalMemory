"""Run a bounded dev pilot; scoring/oracle access is a separate process."""

import argparse
from pathlib import Path

from temporal_memory.evaluation.pilot import run_pilot

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["structured", "live"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--pilot", type=Path, default=ROOT / "configs/phase5.pilot.json")
    parser.add_argument("--runtime", type=Path, default=ROOT / "configs/phase5.runtime.json")
    parser.add_argument("--fixture", type=Path, default=ROOT / "experiments/annotations/dev_inputs_v1.json")
    args = parser.parse_args()
    run_pilot(root=ROOT, archive=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip",
        source_lock=ROOT / "experiments/data/source_lock.json", pilot_path=args.pilot,
        runtime_path=args.runtime, fixture_path=args.fixture, output=args.output, mode=args.mode, env_file=args.env_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
