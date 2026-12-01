"""Read-only checks for the independent backend acceptance dataset.

This validates data integrity, not model quality or approval of draft labels.
Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def validate(directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    sources = read_jsonl(directory / "sources.jsonl")
    queries = read_jsonl(directory / "queries.jsonl")
    expected = read_jsonl(directory / "expected.draft.jsonl")
    scenarios = json.loads((directory / "scenarios.json").read_text(encoding="utf-8"))
    faults = json.loads((directory / "fault-cases.json").read_text(encoding="utf-8"))
    boundaries = json.loads((directory / "boundary-cases.json").read_text(encoding="utf-8"))
    errors = []

    def check(ok, message):
        if not ok:
            errors.append(message)

    def instant(value):
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError(f"timezone required: {value}")
        return result

    counts = dict(sources=len(sources), queries=len(queries), expected=len(expected),
                  scenarios=len(scenarios), faults=len(faults), boundaries=len(boundaries))
    check(counts == manifest["counts"], "counts differ from manifest")
    source_by_id = {item["source_id"]: item for item in sources}
    query_by_id = {item["query_id"]: item for item in queries}
    check(len(source_by_id) == len(sources), "duplicate source_id")
    check(len(query_by_id) == len(queries), "duplicate query_id")
    check(len({item["query_id"] for item in expected}) == len(expected), "duplicate expected query_id")
    check({item["query_id"] for item in expected} == set(query_by_id), "expected/query IDs differ")
    check(len({item["id"] for item in faults}) == len(faults), "duplicate fault ID")
    check(len({item["id"] for item in boundaries}) == len(boundaries), "duplicate boundary ID")
    scenario_ids = {scene["session_id"] for scene in scenarios}
    check(len(scenario_ids) == len(scenarios), "duplicate scenario session")
    listed_sources = [key for scene in scenarios for key in scene["event_ids"]]
    check(len(set(listed_sources)) == len(sources) == len(listed_sources), "scenario source inventory differs")
    check(set(listed_sources) == set(source_by_id), "scenario source IDs differ")

    for source in sources:
        check(set(source) == {"source_id", "session_id", "sequence", "text", "message_at", "known_at"},
              f"{source['source_id']}: invalid input fields")
        check(bool(source["text"].strip()), f"{source['source_id']}: empty source")
        check(source["session_id"] in scenario_ids, f"{source['source_id']}: unknown session")
        check(instant(source["message_at"]) <= instant(source["known_at"]),
              f"{source['source_id']}: message occurs after acquisition")

    for scene in scenarios:
        items = [source_by_id[key] for key in scene["event_ids"]]
        check(all(item["session_id"] == scene["session_id"] for item in items),
              f"{scene['id']}: mixed sessions")
        check([item["sequence"] for item in items] == list(range(1, len(items) + 1)),
              f"{scene['id']}: invalid sequence")
        times = [instant(item["known_at"]) for item in items]
        check(times == sorted(times), f"{scene['id']}: nonchronological knowledge order")

    allowed_query_fields = {"query_id", "session_id", "question", "reference_at", "known_as_of",
                            "checkpoint_after_source", "structured_request", "review_status"}
    for query in queries:
        check(set(query) == allowed_query_fields, f"{query['query_id']}: invalid query input fields")
        check(bool(query["question"].strip()), f"{query['query_id']}: empty question")
        checkpoint = source_by_id[query["checkpoint_after_source"]]
        check(checkpoint["session_id"] == query["session_id"], f"{query['query_id']}: checkpoint session differs")
        check(instant(query["known_as_of"]) == instant(checkpoint["known_at"]),
              f"{query['query_id']}: cutoff differs from checkpoint")
        check(instant(query["known_as_of"]) <= instant(query["reference_at"]),
              f"{query['query_id']}: cutoff after query clock")
        scope = query["structured_request"]
        check(scope["kind"] in {"recall", "association"}, f"{query['query_id']}: invalid kind")
        check(scope["mode"] in {"recall", "latest_known", "strict_history"}, f"{query['query_id']}: invalid mode")
        check((scope["mode"] == "strict_history") == bool(scope["valid_on"]),
              f"{query['query_id']}: history date/mode mismatch")
        if scope["valid_on"]:
            datetime.strptime(scope["valid_on"], "%Y-%m-%d")

    for label in expected:
        query = query_by_id[label["query_id"]]
        check(label["review_status"] == "draft_not_approved", f"{label['query_id']}: draft unexpectedly approved")
        check(label["expected_outcome"] in {"answered", "unknown", "conflicting", "needs_clarification", "unsupported"},
              f"{label['query_id']}: unknown outcome")
        check(bool(label["required_claims"]), f"{label['query_id']}: no expected claims")
        for group in label["proposed_sufficient_source_sets"]:
            check(bool(group) and len(group) == len(set(group)), f"{label['query_id']}: empty/duplicate evidence")
            for key in group:
                source = source_by_id[key]
                check(source["session_id"] == query["session_id"], f"{label['query_id']}: cross-session evidence")
                check(instant(source["known_at"]) <= instant(query["known_as_of"]),
                      f"{label['query_id']}: future evidence {key}")

    for filename, digest in manifest["sha256"].items():
        path = directory / filename
        check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"hash mismatch: {filename}")
    return counts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "data/acceptance/next-v0.1-draft")
    args = parser.parse_args()
    try:
        counts, errors = validate(args.directory)
    except (KeyError, ValueError, TypeError, OSError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"status": "valid" if not errors else "invalid", "counts": counts,
                      "errors": errors, "scope": "dataset_integrity_only",
                      "labels": "draft_not_approved", "system_tests_run": False}, ensure_ascii=False, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
