"""Run V3 offline tests first, then replay frozen model outputs with no APIs."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from temporal_memory.evaluation.reliable_regression import run_regression


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-m", "pytest", "tests/test_reliable_evaluation.py", "-q"], cwd=root, check=True)
    report = run_regression(root, args.output)
    print(json.dumps({"report": str(args.output / "report.json"), "approved_queries": report["approval_audit"]["count"],
                      "saved_runs": list(report["runs"]), "additional_model_calls": 0, "original_inputs_unchanged": report["input_immutability"]["unchanged"]}))
