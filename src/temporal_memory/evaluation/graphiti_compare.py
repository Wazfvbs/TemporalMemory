"""Offline fairness protocol for a fixed Graphiti comparison.

The module contains no Graphiti dependency and makes no model calls.  It
freezes task identity and shared budgets, accepts predictions from either
adapter, and reports comparable metrics without rewriting gold labels.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path
from statistics import mean
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ComparisonConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    protocol: str = "graphiti-comparison-v1"
    graphiti_package: str = "graphiti-core"
    graphiti_version: str = "UNPINNED_UNAVAILABLE"
    model_id: str = "UNSPECIFIED"
    embedding_id: str = "UNSPECIFIED"
    max_facts: int = Field(default=3, ge=1, le=3)
    max_assertions: int = Field(default=3, ge=1, le=3)
    max_source_chars: int = Field(default=8000, ge=1, le=8000)
    known_as_of_policy: Literal["strict"] = "strict"
    input_visibility: Literal["recorded_at_le_known_as_of"] = "recorded_at_le_known_as_of"
    variants: tuple[str, ...] = ("TemporalMemory", "Graphiti")

    @model_validator(mode="after")
    def fair(self):
        if len(self.variants) != 2 or set(self.variants) != {"TemporalMemory", "Graphiti"}:
            raise ValueError("comparison_requires_temporalmemory_and_graphiti")
        return self


class CommonTask(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: str
    scenario_id: str
    category: str
    split: Literal["dev", "validation", "test"]
    query_type: str
    question: str
    known_as_of: str
    valid_at: str | None = None
    metric_scopes: tuple[str, ...] = ()
    public_query_sha256: str


class CommonTaskManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    format: str = "temporalmemory-graphiti-common-v1"
    dataset_name: str
    dataset_version: str
    dataset_manifest_sha256: str
    review_protocol_version: str
    review_sha256: str
    status: Literal["frozen_user_ratified_dev", "not_approved"]
    tasks: tuple[CommonTask, ...]


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: str
    status: Literal["ok", "unknown", "unsupported", "missing", "error"]
    value: Any = None
    evidence_event_ids: tuple[str, ...] = ()
    latency_ms: float | None = Field(default=None, ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    api_cost: float | None = Field(default=None, ge=0)
    error_category: str | None = None


class MetricSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    variant: str
    denominator: int
    answer_correct: int
    answer_accuracy: float | None
    correct_refusal: int
    incorrect_refusal: int
    coverage: float | None
    evidence_precision: float | None
    evidence_recall: float | None
    evidence_f1: float | None
    missing_predictions: int
    semantic_unknown: int
    execution_errors: int
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    prompt_tokens: int
    completion_tokens: int
    api_cost: float | None


class ComparisonReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    format: str = "temporalmemory-graphiti-comparison-report-v1"
    config: ComparisonConfig
    manifest_fingerprint: str
    metrics: tuple[MetricSummary, ...]
    comparable: bool
    limitations: tuple[str, ...]


def build_common_manifest(root: Path, *, review_path=None, data_path=None, dataset_manifest_path=None):
    root = Path(root)
    review_path = review_path or root / "experiments/annotations/dev_review_v2.json"
    data_path = data_path or root / "data/TemporalMemory-Eval-v0.1.0/TemporalMemory-Eval/data/dev.jsonl"
    dataset_manifest_path = dataset_manifest_path or root / "data/TemporalMemory-Eval-v0.1.0/TemporalMemory-Eval/manifest.json"
    review = json.loads(Path(review_path).read_text(encoding="utf-8"))
    dataset_manifest = json.loads(Path(dataset_manifest_path).read_text(encoding="utf-8"))
    by_id = {}
    for line in Path(data_path).read_text(encoding="utf-8").splitlines():
        scenario = json.loads(line)
        for checkpoint in scenario["checkpoints"]:
            for query in checkpoint["queries"]:
                by_id[query["query_id"]] = (scenario, query)
    tasks = []
    for item in review["queries"]:
        if item.get("review_status") != "approved" or not item.get("track_a_eligible"):
            continue
        scenario, query = by_id[item["query_id"]]
        tasks.append(CommonTask(task_id=query["query_id"], scenario_id=scenario["scenario_id"],
            category=scenario["category"], split="dev", query_type=query["query_type"],
            question=query["question"], known_as_of=query["known_as_of"], valid_at=query.get("valid_at"),
            metric_scopes=tuple(item.get("approved_metric_scopes", ())),
            public_query_sha256=item["public_query_sha256"]))
    tasks.sort(key=lambda task: task.task_id)
    return CommonTaskManifest(dataset_name=dataset_manifest["dataset_name"],
        dataset_version=dataset_manifest["version"], dataset_manifest_sha256=sha256(Path(dataset_manifest_path)),
        review_protocol_version=review["protocol_version"], review_sha256=sha256(Path(review_path)),
        status="frozen_user_ratified_dev", tasks=tuple(tasks))


def load_expected_for_scoring(root: Path, manifest: CommonTaskManifest, *, data_path=None):
    """Load gold only inside the scoring process, never into the task manifest."""
    data_path = data_path or Path(root) / "data/TemporalMemory-Eval-v0.1.0/TemporalMemory-Eval/data/dev.jsonl"
    wanted = {task.task_id for task in manifest.tasks}
    result = {}
    for line in Path(data_path).read_text(encoding="utf-8").splitlines():
        scenario = json.loads(line)
        for checkpoint in scenario["checkpoints"]:
            for query in checkpoint["queries"]:
                if query["query_id"] in wanted:
                    result[query["query_id"]] = query["expected"]
    if set(result) != wanted:
        raise ValueError("frozen manifest task is missing from dataset gold")
    return result


def load_predictions(path: Path):
    return [Prediction.model_validate_json(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def manifest_fingerprint(manifest: CommonTaskManifest) -> str:
    return hashlib.sha256(manifest.model_dump_json().encode()).hexdigest()


def graphiti_environment(package="graphiti-core"):
    try:
        version = importlib.metadata.version(package)
        return {"status": "available", "package": package, "version": version}
    except importlib.metadata.PackageNotFoundError:
        return {"status": "not_available", "package": package, "version": None,
                "reason": "install_and_pin_before_paid_comparison"}


def _equal_value(predicted, expected):
    if isinstance(expected, list):
        return sorted(map(str, predicted or [])) == sorted(map(str, expected))
    return predicted == expected


def _percentile(values, percentile):
    values = sorted(values)
    if not values:
        return None
    index = min(len(values) - 1, max(0, round((percentile / 100) * (len(values) - 1))))
    return values[index]


def score_variant(manifest: CommonTaskManifest, expected_by_id: dict[str, dict], predictions: list[Prediction], variant: str):
    by_id = {p.task_id: p for p in predictions}
    correct = correct_refusal = incorrect_refusal = missing = unknown = execution_errors = 0
    precisions, recalls, f1s, covered = [], [], [], []
    latency, prompt_tokens, completion_tokens, costs = [], 0, 0, []
    for task in manifest.tasks:
        expected = expected_by_id.get(task.task_id, {})
        prediction = by_id.get(task.task_id)
        if prediction is None:
            missing += 1
            continue
        if prediction.status == "unknown":
            unknown += 1
            expected_unknown = expected.get("answer_kind") in {"UNKNOWN", "UNSUPPORTED"}
            if expected_unknown:
                correct_refusal += 1
            else:
                incorrect_refusal += 1
        elif prediction.status in {"unsupported", "error"}:
            if prediction.status == "error":
                execution_errors += 1
            if expected.get("answer_kind") in {"UNKNOWN", "UNSUPPORTED"}:
                correct_refusal += 1
            else:
                incorrect_refusal += 1
        else:
            covered.append(task.task_id)
            if _equal_value(prediction.value, expected.get("value")):
                correct += 1
            else:
                incorrect_refusal += 0
        expected_evidence = set(expected.get("evidence_event_ids", ()))
        predicted_evidence = set(prediction.evidence_event_ids)
        if predicted_evidence:
            precision = len(expected_evidence & predicted_evidence) / len(predicted_evidence)
            precisions.append(precision)
        if expected_evidence:
            recall = len(expected_evidence & predicted_evidence) / len(expected_evidence)
            recalls.append(recall)
        if predicted_evidence or expected_evidence:
            p = len(expected_evidence & predicted_evidence) / len(predicted_evidence) if predicted_evidence else 0
            r = len(expected_evidence & predicted_evidence) / len(expected_evidence) if expected_evidence else 1
            f1s.append(2 * p * r / (p + r) if p + r else 0)
        if prediction.latency_ms is not None:
            latency.append(prediction.latency_ms)
        prompt_tokens += prediction.prompt_tokens or 0
        completion_tokens += prediction.completion_tokens or 0
        if prediction.api_cost is not None:
            costs.append(prediction.api_cost)
    denominator = len(manifest.tasks)
    return MetricSummary(variant=variant, denominator=denominator, answer_correct=correct,
        answer_accuracy=correct / denominator if denominator else None, correct_refusal=correct_refusal,
        incorrect_refusal=incorrect_refusal, coverage=len(covered) / denominator if denominator else None,
        evidence_precision=mean(precisions) if precisions else None, evidence_recall=mean(recalls) if recalls else None,
        evidence_f1=mean(f1s) if f1s else None, missing_predictions=missing, semantic_unknown=unknown,
        execution_errors=execution_errors, p50_latency_ms=_percentile(latency, 50),
        p95_latency_ms=_percentile(latency, 95), prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, api_cost=sum(costs) if costs else None)


def compare_predictions(manifest, expected_by_id, config, predictions_by_variant):
    required = {task.task_id for task in manifest.tasks}
    limitations = ["Graphiti is not executed by this offline harness until a pinned adapter is configured.",
                   "Gold labels and unapproved tasks are not altered or added."]
    metrics = []
    comparable = True
    for variant in config.variants:
        predictions = predictions_by_variant.get(variant, [])
        if {p.task_id for p in predictions} - required:
            comparable = False
            limitations.append(f"{variant} returned a task outside the frozen manifest.")
        metrics.append(score_variant(manifest, expected_by_id, predictions, variant))
    return ComparisonReport(config=config, manifest_fingerprint=manifest_fingerprint(manifest),
                            metrics=tuple(metrics), comparable=comparable, limitations=tuple(limitations))
