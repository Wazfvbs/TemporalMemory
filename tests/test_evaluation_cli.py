import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/evaluate_phase5.py"
ARCHIVE = ROOT / "data/TemporalMemory-Eval-v0.1.0.zip"
pytestmark = pytest.mark.skipif(not ARCHIVE.is_file(), reason="optional source archive absent")


def test_offline_probe_and_scorer_preserve_full_denominators(tmp_path):
    probe = tmp_path / "probe.json"
    command = [sys.executable, str(SCRIPT), "probe", "--limit-scenarios", "7", "--output", str(probe)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    metadata = json.loads(probe.read_text(encoding="utf-8"))
    assert metadata["query_count"] == 38 and metadata["scenario_count"] == 7
    assert metadata["paid_api_calls"] == 0 and metadata["formal_experiment"] is False
    score = tmp_path / "score.json"
    result = subprocess.run([sys.executable, str(SCRIPT), "score", "--predictions", str(probe.with_suffix(".jsonl")),
                             "--output", str(score)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(score.read_text(encoding="utf-8"))
    assert report["full_query_count"] == 304 and report["submitted_predictions"] == 38
    assert report["track_a_metrics"] is None and report["track_a_approved_count"] == 0
    assert report["diagnostic_metrics"]["execution_status"] == {"not_supported": 38, "missing": 266}


def test_probe_cannot_be_turned_into_validation_or_paid_batch(tmp_path):
    result = subprocess.run([sys.executable, str(SCRIPT), "probe", "--split", "validation",
                             "--output", str(tmp_path / "forbidden.json")], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0 and not (tmp_path / "forbidden.json").exists()


def test_exported_model_payload_has_no_gold_or_category_metadata(tmp_path):
    output = tmp_path / "inputs.json"
    result = subprocess.run([sys.executable, str(SCRIPT), "inputs", "--output", str(output)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    records = [json.loads(line) for line in output.with_suffix(".jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(records) == 304
    for record in records:
        payload = json.dumps(record["model_input"])
        assert not any(field in payload for field in ("expected", "gold_decisions", "claim_annotations", "category", "TM-S"))
