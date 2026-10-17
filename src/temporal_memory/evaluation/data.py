"""Read the original ZIP without extraction and independently audit its contracts."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


SPLITS = ("dev", "validation", "test")
CATEGORIES = tuple(f"S{i}" for i in range(1, 8))
PREFIX = "TemporalMemory-Eval/"


def strict_loads(raw: str | bytes):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def number(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("nonfinite JSON number")
        return result

    def invalid(_):
        raise ValueError("nonfinite JSON number")
    return json.loads(raw, object_pairs_hook=pairs, parse_float=number, parse_constant=invalid)


def aware(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("knowledge timestamps must include a timezone")
    return result


class ArchiveDataset:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        raw = self.path.read_bytes()
        self.sha256 = sha256(raw).hexdigest()
        self._raw = raw
        with ZipFile(BytesIO(raw)) as archive:
            info = archive.infolist()
            names = [item.filename for item in info]
            if len(names) != len(set(names)) or len(info) > 200 or sum(item.file_size for item in info) > 64_000_000:
                raise ValueError("invalid or oversized dataset archive")
            if any(not name.startswith(PREFIX) or ".." in PurePosixPath(name).parts or "\\" in name for name in names):
                raise ValueError("unexpected dataset archive paths")
            self._members = tuple(item.filename[len(PREFIX):] for item in info if not item.is_dir())

    def read(self, name: str) -> bytes:
        if name not in self._members:
            raise KeyError(name)
        with ZipFile(BytesIO(self._raw)) as archive:
            return archive.read(PREFIX + name)

    def json(self, name: str):
        return strict_loads(self.read(name))

    def rows(self, folder: str, split: str):
        if split not in SPLITS or folder not in {"data", "blind", "eval_requests"}:
            raise ValueError("unknown dataset partition")
        return tuple(strict_loads(line) for line in self.read(f"{folder}/{split}.jsonl").splitlines() if line.strip())

    def lock(self):
        return {"archive_sha256": self.sha256, "dataset_version": self.json("manifest.json")["version"],
                "members": {name: sha256(self.read(name)).hexdigest() for name in sorted(self._members)}}


def blind_projection(row: dict) -> dict:
    return {
        **{key: row[key] for key in ("scenario_id", "category", "split", "timezone")},
        "events": [{key: event[key] for key in ("event_id", "recorded_at", "speaker", "text")} for event in row["events"]],
        "checkpoints": [{
            **{key: checkpoint[key] for key in ("checkpoint_id", "after_event_id", "knowledge_cutoff")},
            "queries": [{key: query[key] for key in ("query_id", "query_type", "question", "valid_at", "known_as_of")}
                        for query in checkpoint["queries"]],
        } for checkpoint in row["checkpoints"]],
    }


def _check_answer(expected: dict) -> bool:
    kind, value = expected["answer_kind"], expected["value"]
    if kind == "UNKNOWN":
        return value is None
    if kind == "INTEGER":
        return type(value) is int
    if kind == "BOOLEAN":
        return type(value) is bool
    if kind == "SCALAR":
        return type(value) in {str, int} or (type(value) is float and math.isfinite(value))
    if kind == "SET":
        return isinstance(value, list) and all(type(item) in {str, int, float, bool} for item in value)
    if kind == "INTERVAL":
        try:
            return (isinstance(value, dict) and set(value) == {"earliest", "latest"}
                    and date.fromisoformat(value["earliest"]) <= date.fromisoformat(value["latest"]))
        except (TypeError, ValueError):
            return False
    return False


def audit_archive(dataset: ArchiveDataset, *, source_lock: dict | None = None, extracted_root: Path | None = None) -> dict:
    from jsonschema import Draft202012Validator, FormatChecker
    from temporal_memory.evaluation.inputs import requests_from_scenario

    errors, warnings = [], []
    manifest, schema = dataset.json("manifest.json"), dataset.json("schema.json")
    # Keep validation local: never resolve a user-supplied external schema reference.
    def check_refs(value):
        if isinstance(value, dict):
            for key in ("$ref", "$dynamicRef", "$recursiveRef"):
                if key in value and (not isinstance(value[key], str) or not value[key].startswith("#/")):
                    raise ValueError("external schema references are not allowed")
            for item in value.values():
                check_refs(item)
        elif isinstance(value, list):
            for item in value:
                check_refs(item)
    check_refs(schema)
    Draft202012Validator.check_schema(schema)
    formats = FormatChecker()
    # jsonschema may omit optional RFC3339 dependencies. Always enforce this locally.
    @formats.checks("date-time", raises=(ValueError, TypeError))
    def strict_timestamp(value):
        return (isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value) is not None
                and aware(value) is not None)
    validator = Draft202012Validator(schema, format_checker=formats)
    actual_lock = dataset.lock()
    if source_lock is not None and actual_lock != source_lock:
        errors.append("source_lock_mismatch")
    if extracted_root is not None:
        for name, digest in actual_lock["members"].items():
            path = extracted_root / name
            if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
                errors.append(f"extracted_copy_mismatch:{name}")
    totals, split_stats = Counter(), {}
    global_ids, families, profiles = set(), defaultdict(set), defaultdict(set)
    event_text_splits, query_text_splits = defaultdict(set), defaultdict(set)
    for split in SPLITS:
        raw = dataset.read(f"data/{split}.jsonl")
        declared = manifest["files"][f"{split}.jsonl"]
        if sha256(raw).hexdigest() != declared["sha256"]:
            errors.append(f"manifest_hash:{split}")
        rows = dataset.rows("data", split)
        categories, query_types, actions, time_kinds = Counter(), Counter(), Counter(), Counter()
        expected_blind, expected_requests = [], []
        for row in rows:
            sid = row.get("scenario_id", "missing")
            def check(condition, code):
                if not condition:
                    errors.append(f"{sid}:{code}")
            schema_errors = list(validator.iter_errors(row))
            if schema_errors:
                errors.extend(f"{sid}:schema:{'/'.join(map(str, item.absolute_path))}:{item.validator}" for item in schema_errors)
                continue
            def unique_id(value):
                check(value not in global_ids, "duplicate_id")
                global_ids.add(value)
            unique_id(sid)
            categories[row["category"]] += 1
            families[row["template_family"]].add(split)
            for key in ("person_id", "project_id"):
                profiles[row["fictional_profile"][key]].add(split)
            check(row["split"] == split, "split_field")
            check(row["dataset_version"] == manifest["version"], "dataset_version")
            events = row["events"]
            event_ids = [event["event_id"] for event in events]
            event_map = {event["event_id"]: event for event in events}
            try:
                times = [aware(event["recorded_at"]) for event in events]
                check(times == sorted(times), "arrival_order")
                claim_ids, claim_arrival = set(), {}
                for event_index, event in enumerate(events):
                    unique_id(event["event_id"])
                    event_text_splits[sha256(event["text"].encode()).hexdigest()].add(split)
                    for claim in event["claim_annotations"]:
                        unique_id(claim["claim_id"])
                        claim_ids.add(claim["claim_id"])
                        claim_arrival[claim["claim_id"]] = event_index
                        check(claim["source_event_ids"] == [event["event_id"]], "claim_provenance")
                        valid = claim["valid_time"]
                        time_kinds[valid["kind"]] += 1
                        if valid["kind"] == "DATE_RANGE":
                            check(date.fromisoformat(valid["earliest"]) <= date.fromisoformat(valid["latest"]), "date_range")
                        elif valid["kind"] in {"POINT", "DATE"}:
                            date.fromisoformat(valid["at"])
                        elif valid["kind"] == "START_KNOWN_END_OPEN":
                            date.fromisoformat(valid["start"])
                        elif valid["kind"] == "START_UNKNOWN_OBSERVED":
                            date.fromisoformat(valid["observed_at"])
                        elif valid["kind"] == "YEAR":
                            check(type(valid["year"]) is int and 1 <= valid["year"] <= 9999, "year")
                        elif valid["kind"] != "UNSPECIFIED":
                            check(False, "unknown_time_kind")
                allowed_claims = claim_ids | {item["derived_claim_id"] for item in row["gold_assumptions"] if "derived_claim_id" in item}
                for assumption in row["gold_assumptions"]:
                    unique_id(assumption["assumption_id"])
                    if "derived_claim_id" in assumption:
                        unique_id(assumption["derived_claim_id"])
                        claim_arrival[assumption["derived_claim_id"]] = event_ids.index(assumption["introduced_as_candidate_after_event_id"])
                check([item["event_id"] for item in row["gold_decisions"]] == event_ids, "decision_sequence")
                for decision_index, decision in enumerate(row["gold_decisions"]):
                    actions[decision["primary_action"]] += 1
                    check(set(decision["affected_claim_ids"]) <= allowed_claims, "decision_targets")
                    check(all(claim_arrival.get(target, len(events)) <= decision_index for target in decision["affected_claim_ids"]), "future_decision_target")
                check([cp["after_event_id"] for cp in row["checkpoints"]] == event_ids, "checkpoint_sequence")
                for cp in row["checkpoints"]:
                    unique_id(cp["checkpoint_id"])
                    index = event_ids.index(cp["after_event_id"])
                    prefix = event_ids[:index + 1]
                    cutoff = aware(cp["knowledge_cutoff"])
                    check(cutoff == times[index], "checkpoint_cutoff")
                    check(cp["available_event_ids"] == prefix, "checkpoint_prefix")
                    check(cp["expected_state"]["evidence_retained_ids"] == prefix, "retained_evidence")
                    for query in cp["queries"]:
                        unique_id(query["query_id"])
                        query_types[query["query_type"]] += 1
                        query_text_splits[sha256(query["question"].encode()).hexdigest()].add(split)
                        known = aware(query["known_as_of"])
                        check(known <= cutoff, "query_cutoff")
                        if query["valid_at"] is not None:
                            date.fromisoformat(query["valid_at"])
                        evidence = query["expected"]["evidence_event_ids"]
                        check(len(evidence) == len(set(evidence)), "duplicate_gold_evidence")
                        check(set(evidence) <= set(prefix), "future_or_missing_gold_evidence")
                        check(all(eid in event_map and aware(event_map[eid]["recorded_at"]) <= known for eid in evidence), "gold_after_known_as_of")
                        check(_check_answer(query["expected"]), "answer_type")
                        if re.search(r"\{[^{}]+\}", query["question"]):
                            warnings.append(f"{query['query_id']}:unresolved_question_placeholder")
                for assumption in row["gold_assumptions"]:
                    introduced = assumption.get("introduced_as_candidate_after_event_id")
                    if introduced is not None:
                        ix = event_ids.index(introduced)
                        check(set(assumption.get("dependency_event_ids", [])) <= set(event_ids[:ix + 1]), "assumption_future_dependency")
                public = blind_projection(row)
                expected_blind.append(public)
                for request in requests_from_scenario(public):
                    expected_requests.append(request.archive_record())
            except (KeyError, ValueError, TypeError) as error:
                # Avoid printing gold contents in exception messages.
                errors.append(f"{sid}:structural_or_temporal_error:{type(error).__name__}")
            totals.update({"scenarios": 1, "events": len(events), "checkpoints": len(row["checkpoints"]),
                           "queries": sum(len(cp["queries"]) for cp in row["checkpoints"])})
        if tuple(expected_blind) != dataset.rows("blind", split):
            errors.append(f"blind_projection_mismatch:{split}")
        if tuple(expected_requests) != dataset.rows("eval_requests", split):
            errors.append(f"eval_requests_mismatch:{split}")
        if dict(categories) != manifest["split_counts"][split] or len(rows) != declared["scenarios"]:
            errors.append(f"manifest_split_counts:{split}")
        split_stats[split] = {"scenarios": len(rows), "events": sum(len(r["events"]) for r in rows),
                              "queries": sum(query_types.values()), "categories": dict(categories),
                              "query_types": dict(query_types), "dataset_actions": dict(actions), "time_kinds": dict(time_kinds)}
    errors.extend(f"template_family_overlap:{family}" for family, splits in families.items() if len(splits) > 1)
    errors.extend(f"profile_id_overlap:{profile}" for profile, splits in profiles.items() if len(splits) > 1)
    if dict(totals) != manifest["totals"]:
        errors.append("manifest_totals")
    warnings.append("synthetic_labels_not_independently_human_reviewed")
    exact_repeats = {"event_texts": sum(len(splits) > 1 for splits in event_text_splits.values()),
                     "question_texts": sum(len(splits) > 1 for splits in query_text_splits.values())}
    if any(exact_repeats.values()):
        warnings.append("cross_split_exact_text_repeats_require_semantic_review")
    return {"audit_passed": not errors, "archive_sha256": dataset.sha256, "dataset_version": manifest["version"],
            "totals": dict(totals), "splits": split_stats, "template_families": len(families),
            "errors": errors, "warnings": warnings, "source_lock": actual_lock,
            "cross_split_exact_repeated_texts": exact_repeats,
            "semantic_review_complete": False, "paid_api_calls": 0}
