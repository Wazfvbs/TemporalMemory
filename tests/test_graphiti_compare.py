"""Fifth batch: frozen fairness protocol and offline comparison metrics."""
import json
from pathlib import Path

from temporal_memory.evaluation.graphiti_compare import (
    ComparisonConfig,
    Prediction,
    build_common_manifest,
    compare_predictions,
    graphiti_environment,
    manifest_fingerprint,
)


ROOT = Path(__file__).resolve().parents[1]


def expected_values(manifest):
    rows = [json.loads(line) for line in (ROOT / "data/TemporalMemory-Eval-v0.1.0/TemporalMemory-Eval/data/dev.jsonl").read_text(encoding="utf-8").splitlines()]
    values = {}
    ids = {task.task_id for task in manifest.tasks}
    for row in rows:
        for checkpoint in row["checkpoints"]:
            for query in checkpoint["queries"]:
                if query["query_id"] in ids:
                    values[query["query_id"]] = query["expected"]
    return values


def test_common_manifest_contains_only_user_ratified_dev_queries():
    manifest = build_common_manifest(ROOT)
    assert manifest.status == "frozen_user_ratified_dev"
    assert len(manifest.tasks) == 19
    assert all(task.split == "dev" and task.public_query_sha256 for task in manifest.tasks)
    assert "value" not in manifest.model_dump_json()
    assert manifest_fingerprint(manifest) == manifest_fingerprint(manifest)


def test_fair_config_freezes_shared_budget_and_variants():
    config = ComparisonConfig(model_id="qwen-test", embedding_id="bge-test")
    assert config.max_facts == 3 and config.max_assertions == 3 and config.max_source_chars == 8000
    assert set(config.variants) == {"TemporalMemory", "Graphiti"}


def test_metrics_distinguish_answer_accuracy_refusal_and_execution_error():
    manifest = build_common_manifest(ROOT)
    expected = expected_values(manifest)
    first = manifest.tasks[0]
    second = manifest.tasks[1]
    predictions = [
        Prediction(task_id=first.task_id, status="ok", value=expected[first.task_id]["value"],
                   evidence_event_ids=tuple(expected[first.task_id]["evidence_event_ids"]), latency_ms=10),
        Prediction(task_id=second.task_id, status="unknown", error_category="semantic_unknown", latency_ms=20),
    ]
    report = compare_predictions(manifest, expected, ComparisonConfig(),
                                 {"TemporalMemory": predictions, "Graphiti": []})
    tm = next(m for m in report.metrics if m.variant == "TemporalMemory")
    assert tm.answer_correct == 1 and tm.semantic_unknown == 1 and tm.coverage is not None
    assert tm.evidence_f1 == 0.5 and report.comparable


def test_missing_and_error_predictions_are_separate():
    manifest = build_common_manifest(ROOT)
    expected = expected_values(manifest)
    pred = Prediction(task_id=manifest.tasks[0].task_id, status="error", error_category="timeout")
    report = compare_predictions(manifest, expected, ComparisonConfig(),
                                 {"TemporalMemory": [pred], "Graphiti": []})
    metric = report.metrics[0]
    assert metric.execution_errors == 1 and metric.missing_predictions == len(manifest.tasks) - 1


def test_out_of_manifest_prediction_marks_comparison_non_comparable():
    manifest = build_common_manifest(ROOT)
    expected = expected_values(manifest)
    pred = Prediction(task_id="not-frozen", status="ok", value="x")
    report = compare_predictions(manifest, expected, ComparisonConfig(),
                                 {"TemporalMemory": [pred], "Graphiti": []})
    assert not report.comparable and any("outside" in item for item in report.limitations)


def test_graphiti_probe_is_non_mutating_and_explicit_when_unavailable():
    result = graphiti_environment("package-that-is-not-installed-temporalmemory")
    assert result["status"] == "not_available" and "pin" in result["reason"]

