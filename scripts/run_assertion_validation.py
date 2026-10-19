"""Execute the newly authorized bounded assertion-v2 live dev validation once."""

import argparse
import json
from pathlib import Path

from temporal_memory.evaluation.assertion_validation import run_validation


ROOT = Path(__file__).resolve().parents[1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--protocol", choices=("assertion-v2", "assertion-v3"), default="assertion-v2")
    args = parser.parse_args()
    layered = args.protocol == "assertion-v3"
    result = run_validation(root=ROOT, config_path=ROOT / ("configs/phase5.layered-validation.json" if layered else "configs/phase5.assertion-validation.json"),
        runtime_path=ROOT / ("configs/assertion.runtime.v3.json" if layered else "configs/assertion.runtime.v2.json"), env_file=ROOT / ".env", output=args.output)
    print(json.dumps(result, ensure_ascii=False))
