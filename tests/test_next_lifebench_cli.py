"""Exercise the CLI against small, local LifeBench-shaped files."""

import json
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing

import pytest

from scripts import run_next_lifebench as cli
from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter, EmbeddingError
from temporal_memory_next.adapters.model import RequestBudgetExceeded
from temporal_memory_next.semantic.contracts import ComparisonResult, MemoryProposalBatch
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


def directory_bytes(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("failed_day_two", [False, True])
def test_queries_only_preserves_source_and_each_checkpoint(tmp_path, person, monkeypatch, failed_day_two):
    historical, output = tmp_path / "historical", tmp_path / "queries"
    extract = MockSemanticAdapter.extract

    def fail_on_second_day(self, source):
        if source.source_id == "overview-2025-01-02":
            raise ValueError("unreadable note")
        return extract(self, source)

    with monkeypatch.context() as original:
        if failed_day_two:
            original.setattr(MockSemanticAdapter, "extract", fail_on_second_day)
        assert cli.main(arguments(person, historical) + ["--mock"]) == int(failed_day_two)
    before = directory_bytes(historical)
    build = cli.build_backend

    def query_backend(*args, **kwargs):
        backend = build(*args, **kwargs)
        del backend["write"]  # Any attempt to dispatch a planned write fails.
        return backend

    monkeypatch.setattr(cli, "build_backend", query_backend)
    monkeypatch.setattr(MockSemanticAdapter, "extract", lambda *a, **k: pytest.fail("unexpected extraction"))
    assert cli.main(arguments(person, output) + ["--mock", "--queries-only-from", str(historical)]) == 0
    assert directory_bytes(historical) == before
    assert (historical / "writes.jsonl").read_bytes() == (output / "writes.jsonl").read_bytes()
    assert audit(output) == audit(historical)
    rows = receipts(output, "predictions.jsonl")
    assert [r["prior_write_failures"] for r in rows] == [0, int(failed_day_two)]
    assert "面条" not in rows[0]["result"]["text"]
    assert "overview-2025-01-02" not in rows[0]["result"]["source_citations"]
    if not failed_day_two:
        assert "面条" in rows[1]["result"]["text"]
    assert audit(output)["future_source_ids"] == []


def test_queries_only_copies_committed_wal_frames_without_touching_source_sidecars(tmp_path, person):
    historical, output = tmp_path / "historical", tmp_path / "queries"
    assert cli.main(arguments(person, historical) + ["--mock"]) == 0
    names = ["memory.sqlite3", "memory.vectors.sqlite3"]
    with ExitStack() as active:
        for name in names:
            db = active.enter_context(closing(sqlite3.connect(historical / name)))
            assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE committed_in_wal (marker TEXT)")
            db.execute("INSERT INTO committed_in_wal VALUES (?)", (name,))
            db.commit()
            assert (historical / (name + "-wal")).stat().st_size > 0
        before = directory_bytes(historical)
        assert cli.main(arguments(person, output) + ["--mock", "--queries-only-from", str(historical)]) == 0
        assert directory_bytes(historical) == before
    for name in names:
        with closing(sqlite3.connect(output / name)) as snapshot:
            assert snapshot.execute("SELECT marker FROM committed_in_wal").fetchall() == [(name,)]


def test_queries_only_can_resume_in_destination_after_query_budget_stop(tmp_path, person, monkeypatch):
    historical, output = tmp_path / "historical", tmp_path / "queries"
    assert cli.main(arguments(person, historical) + ["--mock"]) == 0
    before = directory_bytes(historical)
    monkeypatch.setattr(MockSemanticAdapter, "extract", lambda *a, **k: pytest.fail("unexpected extraction"))
    interpret = MockSemanticAdapter.interpret
    interpreted_days = []

    def limited(self, question, reference_at):
        interpreted_days.append(reference_at.day)
        if interpreted_days == [1, 2]:
            raise RequestBudgetExceeded("request budget exhausted")
        return interpret(self, question, reference_at=reference_at)

    monkeypatch.setattr(MockSemanticAdapter, "interpret", limited)
    args = arguments(person, output) + ["--mock"]
    assert cli.main(args + ["--queries-only-from", str(historical)]) == 1
    assert [r["sequence"] for r in receipts(output, "predictions.jsonl")] == [3]
    assert audit(output)["questions"][1]["issues"] == ["missing_query_result"]
    assert cli.main(args + ["--resume"]) == 0
    assert interpreted_days == [1, 2, 2]
    assert [r["sequence"] for r in receipts(output, "predictions.jsonl")] == [3, 5]
    assert audit(output) == audit(historical)
    assert directory_bytes(historical) == before


@pytest.mark.parametrize("problem", [
    "missing_write", "wrong_id", "duplicate", "ask_sequence", "partial_line",
    "missing_ledger", "missing_database", "corrupt_vector_database", "different_plan", "different_reference_type",
])
def test_queries_only_rejects_incomplete_or_mismatched_inputs_without_repair(tmp_path, person, problem):
    historical, output = tmp_path / "historical", tmp_path / "queries"
    qa = person / "QA_all/QA.json"
    questions = json.loads(qa.read_bytes())
    questions[0]["score_points"][0]["score"] = 1
    qa.write_text(json.dumps(questions), encoding="utf-8")
    assert cli.main(arguments(person, historical) + ["--mock"]) == 0
    ledger = historical / "writes.jsonl"
    lines = receipts(historical, "writes.jsonl")
    if problem in ("missing_write", "wrong_id", "duplicate", "ask_sequence"):
        if problem == "missing_write":
            lines.pop()
        elif problem == "wrong_id":
            lines[-1]["source_id"] = "not-a-planned-source"
        elif problem == "duplicate":
            lines.append(lines[-1])
        else:
            lines[-1]["sequence"] = 3
        ledger.write_text("\n".join(json.dumps(row) for row in lines), encoding="utf-8")
    elif problem == "partial_line":
        with ledger.open("ab") as stream:
            stream.write(b'{"sequence":')
    elif problem == "missing_ledger":
        ledger.unlink()
    elif problem == "missing_database":
        (historical / "memory.sqlite3").unlink()
    elif problem == "corrupt_vector_database":
        (historical / "memory.vectors.sqlite3").write_bytes(b"damaged SQLite header")
    elif problem == "different_plan":
        (historical / "plan.json").write_text("{}", encoding="utf-8")
    else:
        path = historical / "references.json"
        reference = json.loads(path.read_bytes())
        reference[0]["score_points"][0]["score"] = True
        path.write_text(json.dumps(reference), encoding="utf-8")
    before = directory_bytes(historical)
    with pytest.raises(SystemExit):
        cli.main(arguments(person, output) + ["--mock", "--queries-only-from", str(historical)])
    assert not output.exists()
    assert directory_bytes(historical) == before
    assert set(tmp_path.iterdir()) == {person, historical}


def test_queries_only_requires_separate_empty_output_and_a_replay_mode(tmp_path, person):
    historical, output = tmp_path / "historical", tmp_path / "queries"
    assert cli.main(arguments(person, historical) + ["--mock"]) == 0
    before = directory_bytes(historical)
    output.mkdir()
    (output / "marker").touch()
    for dest, switches in ((output, ["--mock"]), (historical, ["--mock"]), (historical / "child", ["--mock"]),
                           (output, ["--dry-run"]), (output, ["--mock", "--resume"])):
        with pytest.raises(SystemExit):
            cli.main(arguments(person, dest) + switches + ["--queries-only-from", str(historical)])
    assert directory_bytes(historical) == before
    assert {p.name for p in output.iterdir()} == {"marker"}


def note_arguments(person, output):
    args = arguments(person, output)
    args[args.index("--mode") + 1] = "notes_and_chats"
    return [*args, "--mock"]


@pytest.fixture
def historical_notes(person, tmp_path, monkeypatch):
    phone = person / "phone_data"
    phone.mkdir()
    notes = [
        ("failed", "01 09:00", "我喜欢吃苹果。"),
        ("pending", "01 10:00", "我使用Rust。"),
        ("future", "02 09:00", "我喜欢吃面条。"),
        ("empty", "02 10:00", "我喜欢吃梨。"),
    ]
    rows = [{"phone_id": sid, "datetime": "2025-01-" + timestamp, "title": "笔记", "content": text}
            for sid, timestamp, text in notes]
    (phone / "note.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    (phone / "agent_chat.json").write_text("[]", encoding="utf-8")
    original_extract = MockSemanticAdapter.extract
    original_compare = MockSemanticAdapter.compare

    def initial_extract(self, source):
        if source.source_id == "note-failed":
            raise ValueError("initial extraction failed")
        if source.source_id == "note-empty":
            return MemoryProposalBatch()
        return original_extract(self, source)

    def initial_compare(self, proposal, candidates):
        if proposal.source_id == "note-pending":
            return ComparisonResult(relation="uncertain", reason="需要澄清")
        return original_compare(self, proposal, candidates)

    historical = tmp_path / "historical-notes"
    with monkeypatch.context() as initial:
        initial.setattr(MockSemanticAdapter, "extract", initial_extract)
        initial.setattr(MockSemanticAdapter, "compare", initial_compare)
        assert cli.main(note_arguments(person, historical)) == 1

    writes = {r["source_id"]: r for r in receipts(historical, "writes.jsonl")}
    assert writes["note-failed"]["error"]["stage"] == "semantic"
    assert writes["note-future"]["result"]["commits"]
    assert writes["note-pending"]["result"]["deferred"]
    assert not writes["note-pending"]["result"]["commits"]
    assert not writes["note-empty"]["result"]["proposal_progress"]
    return historical


@pytest.mark.parametrize("interrupt", [False, True])
def test_backfill_replays_only_empty_sources_at_their_original_checkpoints(
        tmp_path, person, historical_notes, monkeypatch, capsys, interrupt):
    historical = historical_notes
    before = directory_bytes(historical)
    old = {r["source_id"]: r for r in receipts(historical, "writes.jsonl")}
    output = tmp_path / "backfilled"
    args = note_arguments(person, output)
    original = MockSemanticAdapter.extract
    extracted = []

    def record_extract(self, source):
        extracted.append(source.source_id)
        if interrupt and source.source_id == "note-empty" and extracted.count("note-empty") == 1:
            raise RequestBudgetExceeded("request budget exhausted")
        return original(self, source)

    monkeypatch.setattr(MockSemanticAdapter, "extract", record_extract)
    capsys.readouterr()
    assert cli.main(args + ["--queries-only-from", str(historical), "--backfill-empty-writes"]) == int(interrupt)
    assert json.loads(capsys.readouterr().out)["backfill_writes"] == 2
    assert extracted == ["note-failed", "note-empty"]
    if interrupt:
        assert "note-empty" not in {r["source_id"] for r in receipts(output, "writes.jsonl")}
        first_prediction = (output / "predictions.jsonl").read_bytes()
        assert len(first_prediction.splitlines()) == 1
        assert audit(output)["questions"][1]["issues"] == ["missing_query_result"]
        assert cli.main(args + ["--resume"]) == 0
        assert extracted == ["note-failed", "note-empty", "note-empty"]
        assert (output / "predictions.jsonl").read_bytes().startswith(first_prediction)
    writes = receipts(output, "writes.jsonl")
    assert sorted(r["sequence"] for r in writes) == sorted(r["sequence"] for r in old.values())
    restored = {r["source_id"]: r for r in writes}
    assert set(restored) == set(old)
    for sid in ("persona-self-alias", "note-pending", "note-future"):
        assert restored[sid] == old[sid]
    for sid in ("note-failed", "note-empty"):
        assert "error" not in restored[sid] and restored[sid]["result"]["commits"]
    day1, day2 = receipts(output, "predictions.jsonl")
    assert (day1["prior_write_failures"], day2["prior_write_failures"]) == (0, 0)
    assert "苹果" in day1["result"]["text"]
    assert all(value not in day1["result"]["text"] for value in ("面条", "梨"))
    assert all(value in day2["result"]["text"] for value in ("苹果", "面条", "梨"))
    assert audit(output)["future_source_ids"] == []
    assert all(not q["issues"] for q in audit(output)["questions"])
    assert directory_bytes(historical) == before


@pytest.mark.parametrize("new_write_fails", [False, True])
def test_backfill_checks_both_durable_tables_and_already_supported_receipts(
        tmp_path, person, historical_notes, monkeypatch, new_write_fails):
    historical = historical_notes
    rows = receipts(historical, "writes.jsonl")
    # Model sparse historical receipts, including a partial write failure on day two.
    for row in rows:
        if row["source_id"] in {"persona-self-alias", "note-pending"}:
            del row["result"]  # Only the version / clarification in SQLite proves progress.
        elif row["source_id"] == "note-failed":
            row["result"]["proposal_progress"] = [{"proposal_id": "note-failed:p0", "status": "already_supported"}]
        elif row["source_id"] == "note-future":
            row["error"] = {"stage": "comparison", "message": "failed after a commit"}
    (historical / "writes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    before = directory_bytes(historical)
    output = tmp_path / "repaired"
    extracted = []
    original = MockSemanticAdapter.extract

    def backfill(self, source):
        extracted.append(source.source_id)
        if new_write_fails:
            raise ValueError("new extraction failure")
        return original(self, source)

    monkeypatch.setattr(MockSemanticAdapter, "extract", backfill)
    args = note_arguments(person, output) + ["--queries-only-from", str(historical), "--backfill-empty-writes"]
    assert cli.main(args) == int(new_write_fails)
    assert extracted == ["note-empty"]
    result = {r["source_id"]: r for r in receipts(output, "writes.jsonl")}
    for row in rows:
        if row["source_id"] != "note-empty":
            assert result[row["source_id"]] == row
    assert ("error" in result["note-empty"]) == new_write_fails
    assert [r["prior_write_failures"] for r in receipts(output, "predictions.jsonl")] == [1, 2 + int(new_write_fails)]
    assert directory_bytes(historical) == before


def test_backfill_requires_queries_only_from(tmp_path, person, capsys):
    output = tmp_path / "invalid-backfill"
    with pytest.raises(SystemExit):
        cli.main(arguments(person, output) + ["--mock", "--backfill-empty-writes"])
    assert "--backfill-empty-writes requires --queries-only-from" in capsys.readouterr().err
    assert not output.exists()
