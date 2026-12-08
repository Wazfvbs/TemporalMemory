"""Replay the independent storage control through its ordinary public CLI."""

import json
from pathlib import Path
import subprocess
import sys


def test_stored_deadline_and_unrelated_preference_across_cutoffs(tmp_path):
    output = tmp_path / "control"
    script = Path(__file__).resolve().parents[1] / "scripts/check_next_scored_storage.py"
    subprocess.run([sys.executable, "-X", "utf8", str(script), "--output", str(output)], check=True)
    initial, revised = json.loads((output / "predictions.json").read_bytes())
    assert set(initial["sources"]) == {"first", "other"}
    assert set(revised["history"]) == {"first", "other", "correct"}
    assert initial["storage"]["after"] == revised["storage"]["before"]
    assert revised["storage"]["after"] == {"deadline": ["2026-06-18"], "preference": ["Python"]}
    scores = json.loads((output / "scores.json").read_bytes())
    assert [row["outcome"] for row in scores["rows"]] == ["PASS", "PASS"]
    assert scores["resources"]["calls"] == 0
