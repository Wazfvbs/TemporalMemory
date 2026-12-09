"""Exercise the CLI against small, local LifeBench-shaped files."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from scripts import run_next_lifebench as cli
from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter, EmbeddingError
from temporal_memory_next.adapters.model import RequestBudgetExceeded
from temporal_memory_next.semantic.contracts import ComparisonResult
from temporal_memory_next.semantic.mock import MockSemanticAdapter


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


def receipts(output, filename):
    return [json.loads(line) for line in (output / filename).read_bytes().splitlines()]


def audit(output):
    return json.loads((output / "audit.json").read_bytes())


@pytest.mark.parametrize(("stage", "done_writes"), [
    ("embedding", [1]), ("extract", [1]), ("interpret", [1, 2]), ("bind", [1, 2]), ("answer", [1, 2]),
])
def test_budget_stop_and_resume_matches_uninterrupted_run(tmp_path, person, monkeypatch, stage, done_writes):
    output, baseline = tmp_path / "resumed", tmp_path / "baseline"
    args = arguments(person, output) + ["--mock"]
    assert cli.main(arguments(person, baseline) + ["--mock"]) == 0

    with monkeypatch.context() as interrupted:
        if stage == "embedding":
            def exhausted(*args, **kwargs):
                raise EmbeddingError("embedding_request_budget_exhausted")

            interrupted.setattr(DeterministicEmbeddingAdapter, "embed", exhausted)
        elif stage == "extract":
            original = MockSemanticAdapter.extract

            def after_seed(self, source):
                if source.source_id == "persona-self-alias":
                    return original(self, source)
                raise RequestBudgetExceeded("request budget exhausted")

            interrupted.setattr(MockSemanticAdapter, "extract", after_seed)
        else:
            def exhausted(*args, **kwargs):
                # Exercise implicit __context__ as well as the application's explicit __cause__.
                try:
                    raise RequestBudgetExceeded("request budget exhausted")
                except RequestBudgetExceeded:
                    raise RuntimeError("upstream failure")

            interrupted.setattr(MockSemanticAdapter, stage, exhausted)

        assert cli.main(args) == 1

    first_writes = (output / "writes.jsonl").read_bytes()
    assert [row["sequence"] for row in receipts(output, "writes.jsonl")] == done_writes
    assert all("error" not in row for row in receipts(output, "writes.jsonl"))
    assert receipts(output, "predictions.jsonl") == []
    assert [row["issues"] for row in audit(output)["questions"]] == [["missing_query_result"]] * 2
    assert cli.main(args + ["--resume"]) == 0
    assert (output / "writes.jsonl").read_bytes().startswith(first_writes)
    assert [row["sequence"] for row in receipts(output, "writes.jsonl")] == [1, 2, 4]
    assert [row["sequence"] for row in receipts(output, "predictions.jsonl")] == [3, 5]
    assert audit(output) == audit(baseline)


def test_answer_fallback_without_budget_error_still_produces_predictions(tmp_path, person, monkeypatch):
    def bad_output(*args, **kwargs):
        raise ValueError("invalid answer")

    monkeypatch.setattr(MockSemanticAdapter, "answer", bad_output)
    output = tmp_path / "fallback"
    assert cli.main(arguments(person, output) + ["--mock"]) == 0
    assert [r["result"]["answer_mode"] for r in receipts(output, "predictions.jsonl")] == ["fallback", "fallback"]


def test_budget_stop_returns_failure_even_if_window_has_no_questions(tmp_path, person, monkeypatch):
    (person / "QA_all/QA.json").write_text("[]", encoding="utf-8")

    def exhausted(*args, **kwargs):
        raise RequestBudgetExceeded("request budget exhausted")

    monkeypatch.setattr(MockSemanticAdapter, "extract", exhausted)
    output = tmp_path / "writes-only"
    assert cli.main(arguments(person, output) + ["--mock"]) == 1
    assert receipts(output, "writes.jsonl") == []
    assert audit(output)["questions"] == []


@pytest.mark.parametrize("progress", ["commits", "deferred"])
def test_budget_stop_after_durable_proposal_never_replays_source(tmp_path, person, monkeypatch, progress):
    days = person / "daily_draft.json"
    data = json.loads(days.read_bytes())
    data["2025-01"][0]["daily_overview"] = "我喜欢吃苹果和梨。"
    days.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "partial"
    args = arguments(person, output) + ["--mock"]
    compare = MockSemanticAdapter.compare

    def compare_until_pear(self, proposal, candidates):
        if proposal.content.object == "苹果" and progress == "deferred":
            return ComparisonResult(relation="uncertain", reason="ambiguous")
        if proposal.content.object == "梨":
            raise RequestBudgetExceeded("request budget exhausted")
        return compare(self, proposal, candidates)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(MockSemanticAdapter, "compare", compare_until_pear)
        assert cli.main(args) == 1
    writes = receipts(output, "writes.jsonl")
    assert [row["sequence"] for row in writes] == [1, 2]
    assert len(writes[1]["result"][progress]) == 1
    assert writes[1]["error"]["stage"] == "comparison"
    assert receipts(output, "predictions.jsonl") == []
    extract = MockSemanticAdapter.extract
    extracted = []

    def record_extraction(self, source):
        extracted.append(source.source_id)
        return extract(self, source)

    monkeypatch.setattr(MockSemanticAdapter, "extract", record_extraction)
    assert cli.main(args + ["--resume"]) == 1  # The durable write failure remains in the ledger.
    assert extracted == ["overview-2025-01-02"]
    resumed = receipts(output, "writes.jsonl")
    assert resumed[:2] == writes
    assert [row["sequence"] for row in resumed] == [1, 2, 4]
    predictions = receipts(output, "predictions.jsonl")
    assert [(row["sequence"], row["prior_write_failures"]) for row in predictions] == [(3, 1), (5, 1)]


def test_resume_refuses_different_plan_or_references(tmp_path, person):
    output = tmp_path / "complete"
    args = arguments(person, output) + ["--mock"]
    assert cli.main(args) == 0
    files = ["writes.jsonl", "predictions.jsonl", "plan.json", "references.json", "audit.json", "memory.sqlite3"]
    before = {name: (output / name).read_bytes() for name in files}
    different_window = args.copy()
    different_window[different_window.index("--end") + 1] = "2025-01-01"
    with pytest.raises(SystemExit):
        cli.main(different_window + ["--resume"])

    questions = person / "QA_all" / "QA.json"
    rows = json.loads(questions.read_bytes())
    rows[0]["answer"] += "（修订）"
    questions.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.main(args + ["--resume"])
    assert {name: (output / name).read_bytes() for name in files} == before


def test_resume_requires_existing_plan_and_reference_and_rejects_dry_run(tmp_path, person):
    missing = tmp_path / "missing"
    with pytest.raises(SystemExit):
        cli.main(arguments(person, missing) + ["--mock", "--resume"])
    output = tmp_path / "plan-only"
    assert cli.main(arguments(person, output) + ["--dry-run"]) == 0
    with pytest.raises(SystemExit):
        cli.main(arguments(person, output) + ["--dry-run", "--resume"])
    (output / "references.json").unlink()
    with pytest.raises(SystemExit):
        cli.main(arguments(person, output) + ["--mock", "--resume"])
    assert not (output / "memory.sqlite3").exists()


def test_resume_requires_the_database_when_receipts_report_saved_sources(tmp_path, person, capsys):
    output = tmp_path / "saved"
    args = arguments(person, output) + ["--mock"]
    assert cli.main(args) == 0
    database = output / "memory.sqlite3"
    database.rename(tmp_path / "saved-database.sqlite3")
    with pytest.raises(SystemExit):
        cli.main(args + ["--resume"])
    assert "original memory.sqlite3" in capsys.readouterr().err
    assert not database.exists()


def test_resume_compares_reference_json_types_before_opening_a_database(tmp_path, person):
    original = person / "QA_all" / "QA.json"
    questions = json.loads(original.read_bytes())
    questions[0]["score_points"][0]["score"] = 1
    original.write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "plan"
    args = arguments(person, output)
    assert cli.main(args + ["--dry-run"]) == 0
    path = output / "references.json"
    saved = json.loads(path.read_bytes())
    saved[0]["score_points"][0]["score"] = True
    path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.main(args + ["--mock", "--resume"])
    assert not (output / "memory.sqlite3").exists()


@pytest.mark.parametrize("interruption", ["partial_utf8", "missing_newline"])
def test_resume_repairs_interrupted_final_write_but_rejects_corrupt_interior(tmp_path, person, monkeypatch,
                                                                             interruption):
    output = tmp_path / "interrupted"
    args = arguments(person, output) + ["--mock"]
    with monkeypatch.context() as interrupted:
        def exhausted(*args, **kwargs):
            raise RequestBudgetExceeded("request budget exhausted")

        interrupted.setattr(MockSemanticAdapter, "interpret", exhausted)
        assert cli.main(args) == 1

    journal = output / "writes.jsonl"
    prefix = journal.read_bytes()
    if interruption == "partial_utf8":
        with journal.open("ab") as stream:
            stream.write(b'{"source_id":"\xe6')
    else:
        journal.write_bytes(prefix.removesuffix(b"\n"))
    assert cli.main(args + ["--resume"]) == 0
    assert journal.read_bytes().startswith(prefix)
    assert [r["sequence"] for r in receipts(output, "writes.jsonl")] == [1, 2, 4]
    corrupt = prefix + b'{"sequence":\n' + journal.read_bytes()[len(prefix):]
    journal.write_bytes(corrupt)
    with pytest.raises(SystemExit):
        cli.main(args + ["--resume"])
    assert journal.read_bytes() == corrupt


def test_active_replay_excludes_second_process_and_releases_lock(tmp_path, person, monkeypatch):
    output = tmp_path / "single-writer"
    args = arguments(person, output) + ["--mock"]
    build_backend = cli.build_backend

    def competing_process(*build_args, **kwargs):
        assert (output / "replay.lock").exists()
        second = subprocess.run(
            [sys.executable, "-X", "utf8", str(cli.ROOT / "scripts/run_next_lifebench.py"), *args, "--resume"],
            cwd=cli.ROOT, capture_output=True, timeout=15, check=False,
        )
        assert second.returncode != 0 and not (output / "memory.sqlite3").exists()
        assert b"Traceback" not in second.stderr
        return build_backend(*build_args, **kwargs)

    with monkeypatch.context() as running:
        running.setattr(cli, "build_backend", competing_process)
        assert cli.main(args) == 0
    assert cli.main(args + ["--resume"]) == 0
