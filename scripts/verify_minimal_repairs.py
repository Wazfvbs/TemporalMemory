"""Gate Stage C with offline tests, then replay old observations without APIs."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from temporal_memory.evaluation.repair_regression import run_repair_regression


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-m", "pytest", "tests/test_minimal_repairs.py", "-q"], cwd=root, check=True)
    report = run_repair_regression(root, args.output)
    print(json.dumps({"report": str(args.output / "report.json"), "additional_model_calls": report["additional_model_calls"],
                      "original_inputs_unchanged": report["input_immutability"]["unchanged"]}))
