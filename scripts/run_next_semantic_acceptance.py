"""Opt-in, single-attempt live diagnostic of the five independent S tasks.

Reference projections are hand-authored structural checks, not semantic accuracy.
No database, application use case, old backend, API server or retry is involved.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import time
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values
from pydantic import ValidationError

from temporal_memory_next.adapters.model import HttpModelTransport, ModelResponseError
from temporal_memory_next.memory.models import MemoryProposal, MemoryView, SourceMessage
from temporal_memory_next.retrieval.contracts import QueryNeed
from temporal_memory_next.semantic.contracts import AnswerContext
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data/acceptance/semantic-v1/cases.json"
TASKS = ("extract", "compare", "interpret", "bind", "answer")


def save(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def typed(schema, value):
    return schema.model_validate_json(json.dumps(value, ensure_ascii=False))


def invoke(adapter: RemoteSemanticAdapter, task: str, inputs: dict):
    """Only this input projection crosses into S; references stay in the runner."""
    if task == "extract":
        return adapter.extract(typed(SourceMessage, inputs["source"]))
    if task == "compare":
        return adapter.compare(
            typed(MemoryProposal, inputs["proposal"]),
            tuple(typed(MemoryView, item) for item in inputs["candidates"]),
        )
    if task == "interpret":
        return adapter.interpret(
            inputs["question"], reference_at=datetime.fromisoformat(inputs["reference_at"])
        )
    if task == "bind":
        return adapter.bind(
            inputs["question"], typed(QueryNeed, inputs["need"]),
            tuple(typed(MemoryView, item) for item in inputs["candidates"]),
        )
    if task == "answer":
        return adapter.answer(inputs["question"], typed(AnswerContext, inputs["context"]))
    raise ValueError(f"unsupported_acceptance_task:{task}")


def projection_differences(actual, expected, path="result") -> list[dict]:
    """Exact values/order for the reference fields; other fields are unscored."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        differences = []
        for key, wanted in expected.items():
            if key not in actual:
                differences.append({"path": f"{path}.{key}", "expected": wanted, "missing": True})
            else:
                differences.extend(projection_differences(actual[key], wanted, f"{path}.{key}"))
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        differences = []
        if len(actual) != len(expected):
            differences.append({"path": path + ".length", "expected": len(expected), "actual": len(actual)})
        for index, (got, wanted) in enumerate(zip(actual, expected)):
            differences.extend(projection_differences(got, wanted, f"{path}[{index}]"))
        return differences
    if type(actual) is type(expected) and actual == expected:
        return []
    return [{"path": path, "expected": expected, "actual": actual}]


def error_category(exc: Exception) -> str:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, httpx.TransportError):
        return "transport"
    if isinstance(exc, ModelResponseError):
        return "http" if str(exc).startswith("model_http_") else "model_response"
    if isinstance(exc, ValidationError):
        return "schema"
    if isinstance(exc, (json.JSONDecodeError, KeyError, IndexError, TypeError)):
        return "response_format"
    if isinstance(exc, ValueError):
        return "semantic_normalization"
    return "execution"


def call_records(out: Path) -> list[dict]:
    path = out / "calls/calls.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def percentile(values: list[float], fraction: float):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low, high = math.floor(position), math.ceil(position)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (position - low), 4)


def metrics(rows: list[dict], calls: list[dict]) -> dict:
    latencies = [item["latency_seconds"] for item in calls]
    usage = Counter()
    for call in calls:
        for key, count in (call.get("usage") or {}).items():
            if key.endswith("tokens") and isinstance(count, int) and not isinstance(count, bool):
                usage[key] += count
    completed = [row for row in rows if row["status"] == "OK"]
    return {
        "cases": len(rows), "calls": len(calls),
        "statuses": dict(Counter(row["status"] for row in rows)),
        "case_errors": dict(Counter(row["error"]["category"] for row in rows if row.get("error"))),
        "model_call_errors": sum(call["status"] != "ok" for call in calls),
        "reference_checked": len(completed),
        "reference_matches": sum(row["reference_match"] is True for row in completed),
        "reference_differences": sum(row["reference_match"] is False for row in completed),
        "usage_reported": dict(usage),
        "calls_without_usage": sum(call.get("usage") is None for call in calls),
        "latency_p50_seconds": percentile(latencies, 0.50),
        "latency_p95_seconds": percentile(latencies, 0.95),
        "cost": None, "cost_status": "unknown_no_price_configured",
    }


def checkpoint(out: Path, rows: list[dict], stop_reason: str | None, finished: bool) -> None:
    calls = call_records(out)
    save(out / "results.json", rows)
    save(out / "summary.json", {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "finished": finished, "stop_reason": stop_reason,
        "evaluation_scope": "independent_semantic_tasks_with_fixed_inputs_and_candidates",
        "interpretation": "reference_match is strict structural projection agreement, not semantic accuracy",
        "reference_match_method": "strict_partial_projection_including_list_order_and_reference_wording",
        "semantic_review": "manual_review_required_including_free_text_and_semantic_equivalence",
        "latency_method": "linear_interpolation_of_actual_HTTP_attempt_latencies_including_errors",
        "bge_calls": 0, "retry_count": 0,
        "overall": metrics(rows, calls),
        "tasks": {task: metrics([r for r in rows if r["task"] == task],
                                [c for c in calls if c["task"] == task]) for task in TASKS},
    })


def freeze(out: Path, corpus: dict, transport: HttpModelTransport, base_url: str,
           *, all_case_count: int | None = None) -> None:
    package = ROOT / "src/temporal_memory_next"
    files = [CORPUS, CORPUS.with_name("manifest.json"), CORPUS.with_name("README.md"),
             Path(__file__).resolve(), *sorted(package.rglob("*.py"))]
    hashes = {}
    for source in files:
        relative = source.relative_to(ROOT)
        target = out / "archive" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        hashes[relative.as_posix()] = hashlib.sha256(target.read_bytes()).hexdigest()
    save(out / "frozen-config.json", {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset_protocol": corpus["protocol"],
        "dataset_semantic_protocol": corpus["semantic_protocol"],
        "semantic_protocol": RemoteSemanticAdapter.protocol,
        "prompt_version": RemoteSemanticAdapter.prompt_version,
        "model": transport.model, "host": urlsplit(base_url).hostname,
        "max_requests": transport.max_requests, "max_tokens": transport.max_tokens,
        "timeout_seconds": transport.timeout, "temperature": transport.temperature,
        "enable_thinking": transport.enable_thinking,
        "retry_count": 0, "max_calls_per_case": 1, "stop_after_consecutive_transport_errors": 2,
        "cost": None, "bge_calls": 0, "hashes": hashes,
        "all_case_count": all_case_count if all_case_count is not None else len(corpus["records"]),
        "selected_case_ids": [case["case_id"] for case in corpus["records"]],
        "task_counts": dict(Counter(case["task"] for case in corpus["records"])),
    })


def run(out: Path, corpus: dict, transport: HttpModelTransport, *, secrets: tuple[str, ...] = ()) -> None:
    adapter = RemoteSemanticAdapter(transport)
    rows = [{"case_id": case["case_id"], "task": case["task"], "title": case["title"],
             "input": case["inputs"], "status": "NOT_RUN", "result": None, "error": None,
             "latency_seconds": None, "call_sequences": [], "reference_match": None,
             "reference_differences": None, "expected_projection": case["expected_projection"],
             "manual_review": "required", "review_criteria": case["review"]["criteria"]}
            for case in corpus["records"]]
    (out / "cases").mkdir()
    for row in rows:
        save(out / "cases" / f"{row['case_id']}.json", row)
    stop_reason, failures = None, 0
    checkpoint(out, rows, stop_reason, False)
    try:
        for row in rows:
            row["status"] = "RUNNING"
            row["started_at"] = datetime.now(timezone.utc).isoformat()
            save(out / "cases" / f"{row['case_id']}.json", row)
            started, before = time.perf_counter(), transport.calls
            try:
                result = invoke(adapter, row["task"], row["input"])
                row["result"] = result.model_dump(mode="json")
                row["reference_differences"] = projection_differences(row["result"], row["expected_projection"])
                row["reference_match"] = not row["reference_differences"]
                row["status"], failures = "OK", 0
            except Exception as exc:
                category = error_category(exc)
                detail = str(exc)
                for secret in secrets:
                    if secret:
                        detail = detail.replace(secret, "[redacted]")
                row["status"] = "ERROR"
                row["error"] = {"category": category, "type": type(exc).__name__, "detail": detail}
                failures = failures + 1 if category in {"http", "timeout", "transport"} else 0
            finally:
                row["latency_seconds"] = round(time.perf_counter() - started, 4)
                row["call_sequences"] = list(range(before + 1, transport.calls + 1))
                row["calls"] = [call for call in call_records(out) if call["sequence"] in row["call_sequences"]]
                save(out / "cases" / f"{row['case_id']}.json", row)
                checkpoint(out, rows, stop_reason, False)
            print(f"{row['case_id']} {row['task']} {row['status']}", flush=True)
            if failures >= 2:
                stop_reason = "two_consecutive_transport_failures"
                break
    except KeyboardInterrupt:
        stop_reason = "interrupted"
        for row in rows:
            if row["status"] == "RUNNING":
                row["status"] = "INTERRUPTED"
                row["error"] = {"category": "interrupted", "type": "KeyboardInterrupt", "detail": "run_interrupted"}
    finally:
        for row in rows:
            if row["status"] == "NOT_RUN":
                row["not_run_reason"] = stop_reason or "run_did_not_reach_case"
                print(f"{row['case_id']} {row['task']} NOT_RUN", flush=True)
            save(out / "cases" / f"{row['case_id']}.json", row)
        checkpoint(out, rows, stop_reason, True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh run directory; existing paths are refused")
    parser.add_argument("--execute-live", action="store_true", help="Permit at most 30 paid Qwen calls, without retries")
    parser.add_argument("--disable-thinking", action="store_true", help="Per-run override only; never edits .env")
    parser.add_argument("--case-id", nargs="+", help="Unique case IDs; execution keeps original corpus order")
    args = parser.parse_args()
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    records = corpus["records"]
    if not 1 <= len(records) <= 30 or any(case["task"] not in TASKS for case in records):
        parser.error("Corpus must contain 1..30 cases from the five supported tasks")
    all_case_count = len(records)
    if args.case_id:
        selected = set(args.case_id)
        if len(selected) != len(args.case_id):
            parser.error("--case-id values must be unique")
        unknown = selected - {case["case_id"] for case in records}
        if unknown:
            parser.error("Unknown case IDs: " + ", ".join(sorted(unknown)))
        records = [case for case in records if case["case_id"] in selected]
        corpus = {**corpus, "records": records}
    if not args.execute_live:
        print(f"DRY_RUN: {len(records)} cases selected; no requests or output created. Enable with --execute-live.")
        return
    out = args.output.resolve()
    if out.exists():
        parser.error("Output already exists; choose a new directory")
    values = dict(dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False)) | dict(os.environ)

    def setting(name, default=None):
        return values.get("TEMPORAL_MEMORY_" + name) or default

    base, model = setting("QWEN_BASE_URL"), setting("QWEN_MODEL")
    if not base or not model:
        parser.error("Missing Qwen base URL or model configuration")
    thinking, key = setting("ENABLE_THINKING"), setting("QWEN_API_KEY", "")
    out.mkdir(parents=True, exist_ok=False)
    transport = HttpModelTransport(
        base_url=base, model=model, api_key=key, audit_dir=out / "calls",
        max_requests=len(records), max_tokens=int(setting("MAX_TOKENS", "1024")),
        timeout=float(setting("QWEN_TIMEOUT_SECONDS", setting("TIMEOUT_SECONDS", "60"))),
        temperature=float(setting("TEMPERATURE", "0")),
        enable_thinking=False if args.disable_thinking else None if thinking is None else thinking.lower() == "true",
    )
    freeze(out, corpus, transport, base, all_case_count=all_case_count)
    run(out, corpus, transport, secrets=(key, base))


if __name__ == "__main__":
    main()
