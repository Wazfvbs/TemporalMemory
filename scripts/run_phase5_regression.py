"""Run the authorized S1/S2/S6 live regression once; no scoring/gold access."""

import argparse
from pathlib import Path

from temporal_memory.evaluation.pilot import run_pilot

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run_pilot(root=ROOT, archive=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip",
              source_lock=ROOT / "experiments/data/source_lock.json",
              pilot_path=ROOT / "configs/phase5.repair-regression.json",
              runtime_path=ROOT / "configs/phase5.runtime.json",
              fixture_path=None, output=args.output, mode="live", env_file=ROOT / ".env",
              repair_regression=True)


if __name__ == "__main__":
    main()
