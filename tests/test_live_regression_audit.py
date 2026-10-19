"""Persisted-evidence audit must reject plausible but altered model results."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.experiment import run_scenario
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.telemetry import CallLedger, FixtureEmbedding
from temporal_memory.providers.config import load_settings

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("live_regression_report", ROOT / "scripts/report_phase5_regression.py")
REPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPORT)


@pytest.fixture(scope="module")
def saved_run(tmp_path_factory):
    output = tmp_path_factory.mktemp("live-audit-offline")
    row = next(r for r in ArchiveDataset(ROOT / "data/TemporalMemory-Eval-v0.1.0.zip").rows("blind", "dev") if r["scenario_id"] == "TM-S6-001")
    config = load_settings(ROOT / "configs/phase5.runtime.json")
    fixture = json.loads((ROOT / "experiments/annotations/dev_inputs_v1.json").read_bytes())["events"]
    ledger = CallLedger()
    trace = run_scenario(row, config, FixtureEmbedding(), output=output / row["scenario_id"], ledger=ledger, fixture=fixture)
    predictions = trace.pop("predictions")
    assert not ledger.calls
    cases = {c.query_id: c for c in requests_from_scenario(row)}
    return output, predictions, {row["scenario_id"]: trace}, cases


def test_offline_persisted_audit_accepts_original_unknown_and_known_time(saved_run):
    output, predictions, traces, cases = saved_run
    audit = REPORT.audit_predictions(output, {"pilot": {"fact_budget": 3, "context_chars": 8000}}, predictions, traces, cases)
    assert all(v["checked_queries"] == 5 and v["unknown_explanations_recomputed"] >= 2 for v in audit.values())


@pytest.mark.parametrize("change,expected", [
    ("future", "future or foreign"),
    ("wrong_answer", "independently recomposed"),
    ("false_explanation", "persisted UNKNOWN"),
    ("false_reason", "persisted UNKNOWN"),
])
def test_persisted_audit_rejects_prediction_tampering(saved_run, change, expected):
    output, saved_predictions, traces, cases = saved_run
    predictions = copy.deepcopy(saved_predictions)
    qid = "TM-S6-001-Q1" if change == "wrong_answer" else "TM-S6-001-Q4"
    index = next(i for i, p in enumerate(predictions["Ours"]) if p.query_id == qid)
    original = predictions["Ours"][index]
    changes = {
        "future": {"evidence_event_ids": (*original.evidence_event_ids, "TM-S6-001-E3")},
        "wrong_answer": {"value": "上海"},
        "false_explanation": {"explanation": "fabricated justification"},
        "false_reason": {"uncertainty_reason": "conflicting_evidence"},
    }
    modified = original.model_copy(update=changes[change])
    predictions["Ours"][index] = modified
    with pytest.raises(ValueError, match=expected):
        REPORT.audit_predictions(output, {"pilot": {"fact_budget": 3, "context_chars": 8000}}, predictions, traces, cases)
