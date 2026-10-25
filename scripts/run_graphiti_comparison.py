"""Prepare and inspect the offline Graphiti comparison protocol.

This command never installs Graphiti or calls a model.  It writes only the
approved common-task manifest and an environment report when requested.
"""
import argparse
import json
from pathlib import Path

from temporal_memory.evaluation.graphiti_compare import (
    ComparisonConfig,
    build_common_manifest,
    graphiti_environment,
    load_expected_for_scoring,
    load_predictions,
    compare_predictions,
)


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=root / "experiments/refactor/graphiti-common-v1.json")
    parser.add_argument("--probe", action="store_true", help="write the local Graphiti package probe")
    parser.add_argument("--probe-output", type=Path, default=root / "experiments/refactor/graphiti-environment-v1.json")
    parser.add_argument("--temporalmemory-predictions", type=Path)
    parser.add_argument("--graphiti-predictions", type=Path)
    parser.add_argument("--report", type=Path, default=root / "experiments/refactor/graphiti-comparison-report-v1.json")
    args = parser.parse_args()
    manifest = build_common_manifest(root)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    result = {"manifest": str(args.manifest.relative_to(root)), "task_count": len(manifest.tasks),
              "protocol": manifest.review_protocol_version,
              "comparison_config": ComparisonConfig().model_dump(mode="json")}
    if args.probe:
        args.probe_output.parent.mkdir(parents=True, exist_ok=True)
        probe = graphiti_environment()
        args.probe_output.write_text(json.dumps(probe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["graphiti_environment"] = probe
    if args.temporalmemory_predictions or args.graphiti_predictions:
        if not args.temporalmemory_predictions or not args.graphiti_predictions:
            parser.error("both prediction files are required for scoring")
        expected = load_expected_for_scoring(root, manifest)
        report = compare_predictions(manifest, expected, ComparisonConfig(), {
            "TemporalMemory": load_predictions(args.temporalmemory_predictions),
            "Graphiti": load_predictions(args.graphiti_predictions),
        })
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
        result["report"] = str(args.report.relative_to(root))
        result["comparable"] = report.comparable
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
