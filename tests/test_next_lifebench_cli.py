"""Exercise the CLI against small, local LifeBench-shaped files."""

import json
import sqlite3
from contextlib import closing

import pytest

from scripts import run_next_lifebench as cli


@pytest.fixture
def person(tmp_path):
    directory = tmp_path / "demo"
    (directory / "QA_all").mkdir(parents=True)
    days, questions = [], []
    for day, preference in (("2025-01-01", "苹果"), ("2025-01-02", "面条")):
        days.append({"date": day, "daily_overview": f"我喜欢吃{preference}。"})
        questions.append({"ask_time": day, "question": "我喜欢吃什么？", "answer": "仅限离线核对",
                          "score_points": [{"description": "仅限人工评分", "score": 5}],
                          "required_events_id": ["reference-only-event"]})
    for file, data in (("persona.json", {"name": "小梅"}), ("daily_draft.json", {"2025-01": days}),
                       ("QA_all/QA.json", questions)):
        (directory / file).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return directory


def arguments(person, output):
    return ["--person-dir", str(person), "--start", "2025-01-01", "--end", "2025-01-02",
            "--mode", "daily_overview", "--output", str(output)]


@pytest.mark.parametrize("switches", [[], ["--dry-run"]])
def test_dry_run_only_writes_separated_plan_and_references(tmp_path, person, monkeypatch, switches, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("dry-run attempted to construct a backend or a transport")

    monkeypatch.setattr(cli, "build_backend", forbidden)
    monkeypatch.setattr(cli, "live_backend_options", forbidden)
    output = tmp_path / "plan"
    assert cli.main(arguments(person, output) + switches) == 0
    assert {file.name for file in output.iterdir()} == {"plan.json", "references.json"}
    summary = json.loads(capsys.readouterr().out)
    assert (summary["sources"], summary["questions"], summary["checkpoints"]) == (3, 2, 2)
    plan = (output / "plan.json").read_text(encoding="utf-8")
    references = (output / "references.json").read_text(encoding="utf-8")
    for marker in ("仅限离线核对", "仅限人工评分", "reference-only-event"):
        assert marker in references and marker not in plan


def test_mock_cli_runs_both_checkpoints_and_does_not_reuse_previous_artifacts(tmp_path, person, monkeypatch):
    monkeypatch.setattr(cli, "live_backend_options", lambda *args, **kwargs: pytest.fail("live setup in mock"))
    output = tmp_path / "mock"
    argv = arguments(person, output) + ["--mock"]
    assert cli.main(argv) == 0
    predictions_file = output / "predictions.jsonl"
    contents = predictions_file.read_text(encoding="utf-8")
    predictions = [json.loads(line) for line in contents.splitlines()]
    audit = json.loads((output / "audit.json").read_text(encoding="utf-8"))
    assert len(predictions) == audit["question_count"] == 2
    assert audit["status_counts"] == {"supported": 2}
    assert audit["future_source_ids"] == []
    assert all(not row["issues"] for row in audit["questions"])
    assert "苹果" in predictions[0]["result"]["text"] and "面条" not in predictions[0]["result"]["text"]
    assert "面条" in predictions[1]["result"]["text"]
    assert all(marker not in contents for marker in ("仅限离线核对", "仅限人工评分", "reference-only-event"))
    assert len((output / "writes.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    with closing(sqlite3.connect(output / "memory.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone() == (3,)
    with pytest.raises(SystemExit):
        cli.main(argv)
    assert predictions_file.read_text(encoding="utf-8") == contents
