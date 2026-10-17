import json
import subprocess
import sys
from pathlib import Path


def test_mock_phase3_cli_records_mode_and_development_only_retrieval(tmp_path):
    root = Path(__file__).resolve().parents[1]
    output = tmp_path / "mock-report.json"
    result = subprocess.run(
        [sys.executable, str(root / "scripts/verify_phase3.py"), "--mock", "--output", str(output)],
        cwd=root, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["execution_mode"] == "mock"
    assert report["model_quality_verified"] is False
    assert report["integration_checks_passed"] is True
    assert [case["actions"] for case in report["cases"]] == [["ADD"], ["SUPERSEDE"]]
    assert report["retrieval"]["model"]["is_mock"] is True
    assert report["retrieval"]["purpose"] == "development_smoke_only"
    assert report["retrieval"]["dataset_sha256"]
