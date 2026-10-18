"""Build an offline approval package without executing models or experiments."""

import argparse
import json
from pathlib import Path

from temporal_memory.review.bundle import build_bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Default: repository root")
    parser.add_argument("--name", default="TemporalMemory-Review-v1", help="Use a new name for a new package")
    args = parser.parse_args()
    print(json.dumps(build_bundle(Path(__file__).resolve().parents[1], args.output, args.name), ensure_ascii=False, indent=2))
