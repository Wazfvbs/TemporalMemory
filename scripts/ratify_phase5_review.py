"""Record explicit adoption of the complete AI review, without running models."""

import argparse
import json
from pathlib import Path

from temporal_memory.evaluation.adjudication import ratify_report, rescore_saved_runs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accept-all-ai", action="store_true", required=True)
    parser.add_argument("--authorization-text", required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--date", required=True, help="Explicit YYYY-MM-DD of the user's authorization")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    accepted = ratify_report(root, authorization_text=args.authorization_text, reviewer=args.reviewer, review_date=args.date)
    report = rescore_saved_runs(root)
    print(json.dumps({"adopted_units": accepted["adopted_unit_count"], "approved_answer_queries": accepted["approved_query_count"],
                      "rescored_saved_runs": list(report["runs"]), "additional_model_calls": 0, "formal_experiment": False}))
