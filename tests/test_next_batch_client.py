"""An external file client uses only public writes, snapshots and source lookups."""

from datetime import date, datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

from temporal_memory_next.adapters.batch import SourceBatchClient
from temporal_memory_next.adapters.batch_contracts import BatchFileLine, BatchImportReport
from temporal_memory_next.application.contracts import BrowseRequest
from temporal_memory_next.bootstrap import build_backend, build_runtime
from temporal_memory_next.semantic.mock import MockSemanticAdapter


pytestmark = pytest.mark.next
CUTOFF = datetime(2025, 1, 15, tzinfo=timezone.utc)
IMPORT_TIME = datetime(2030, 7, 8, tzinfo=timezone.utc)


def source_line(source_id, *, text="我喜欢咖啡", day=2, session="甲"):
    return json.dumps({
        "source_id": source_id, "session_id": session, "text": text,
        "message_at": "2024-12-01T12:00:00+08:00", "known_at": f"2025-01-{day:02}T09:00:00+08:00",
    }, ensure_ascii=False)


def client_for(backend):
    return SourceBatchClient(write=backend["write"], browse=backend["browse"])


def test_chronological_import_separates_all_clocks_and_tolerates_bad_rows(tmp_path):
    class RecordingAdapter(MockSemanticAdapter):
        seen = []

        def extract(self, source):
            self.seen.append(source.source_id)
            return super().extract(source)

    semantic = RecordingAdapter()
    backend = build_backend(tmp_path / "memory.sqlite3", semantic=semantic)
    client = client_for(backend)
    bronze = source_line("甲-源", day=2)
    late = source_line("后", text="我使用 Python", day=20)
    same_time = source_line("同刻", text="我喜欢茶", day=2)
    missing_clock = json.loads(source_line("坏时间"))
    del missing_clock["known_at"]
    report = client.import_lines([late, b"\xff", bronze, "{}", same_time, bronze,
                                  source_line("甲-源", text="改写原文"), json.dumps(missing_clock)],
                                 imported_at=IMPORT_TIME)
    assert semantic.seen == ["甲-源", "同刻", "后"]
    assert [row["line"] for row in report["rows"]] == list(range(1, 9))
    assert report["counts"] == {"executed": 3, "invalid_input": 3, "source_already_present": 1,
                                "source_conflict": 1}
    assert report["write_status_counts"] == {"completed": 3}
    assert datetime.fromisoformat(report["imported_at"]) == IMPORT_TIME
    saved = backend["browse"].source("甲", "甲-源", known_as_of=CUTOFF)
    assert saved.text == "我喜欢咖啡"
    assert saved.known_at.isoformat() == "2025-01-02T09:00:00+08:00"
    assert saved.message_at.isoformat() == "2024-12-01T12:00:00+08:00"
    assert {r.content.object for r in backend["browse"].browse(
        BrowseRequest(session_id="甲", known_as_of=CUTOFF)).records} == {"茶", "咖啡"}


def test_export_uses_the_application_view_and_reimport_is_idempotent_after_reopen(tmp_path):
    db = tmp_path / "memory.sqlite3"
    writer = client_for(build_backend(db))
    writer.import_lines([source_line("初"), source_line("补充"), source_line("未来", day=18),
                         source_line("其他", session="乙"), source_line("无采用", text="未解析")])
    backend = build_backend(db)
    client = client_for(backend)
    lines = client.export_lines("甲", known_as_of=CUTOFF, valid_on=date(2025, 1, 10))
    metadata, *sources = map(json.loads, lines)
    request = BrowseRequest(session_id="甲", known_as_of=CUTOFF, valid_on=date(2025, 1, 10))
    actual = backend["browse"].browse(request)
    assert metadata["request"] == request.model_dump(mode="json")
    assert metadata["view"] == actual.model_dump(mode="json")
    assert metadata["scope"] == "adopted_view_and_referenced_sources"
    assert {row["source_id"] for row in sources} == {"初", "补充"}
    assert all(row["text"] == "我喜欢咖啡" and row["session_id"] == "甲" for row in sources)
    memory = actual.records[0]
    versions_before = backend["browse"].versions("甲", memory.memory_id)
    repeat = client.import_lines(lines)
    assert repeat["counts"] == {"export_metadata": 1, "source_already_present": 2}
    assert repeat["write_status_counts"] == {}
    assert backend["browse"].versions("甲", memory.memory_id) == versions_before
    other = build_backend(tmp_path / "other" / "memory.sqlite3")
    imported = client_for(other).import_lines(lines)
    assert imported["counts"] == {"export_metadata": 1, "executed": 2}
    cloned = other["browse"].browse(request)
    assert [(r.content, set(r.source_ids)) for r in cloned.records] == [
        (r.content, set(r.source_ids)) for r in actual.records]


def test_saved_source_after_failed_write_is_reported_without_reexecution(tmp_path):
    class BrokenExtraction(MockSemanticAdapter):
        def extract(self, source):
            if source.source_id == "故障":
                raise TimeoutError("offline simulated timeout")
            return super().extract(source)

    db = tmp_path / "memory.sqlite3"
    client = client_for(build_backend(db, semantic=BrokenExtraction()))
    report = client.import_lines([source_line("故障"), source_line("健康")])
    assert report["counts"] == {"failed": 1, "executed": 1}
    assert report["write_status_counts"] == {"incomplete": 1, "completed": 1}
    failure = report["rows"][0]
    assert failure["error"]["stage"] == "semantic" and failure["write"]["source_saved"]
    retry = client_for(build_backend(db)).import_lines([source_line("故障")])
    assert retry["counts"] == {"source_already_present": 1}
    assert retry["rows"][0]["write"] is None


def test_partial_and_deferred_messages_keep_distinct_public_outcomes(tmp_path):
    client = client_for(build_backend(tmp_path / "memory.sqlite3"))
    lines = [source_line("待确认", text="更正甲项目截止日期是2026-01-20"),
             source_line("部分", text="我喜欢茶；更正乙项目截止日期是2026-02-10")]
    report = client.import_lines(lines)
    assert report["write_status_counts"] == {"needs_clarification": 1, "partial": 1}
    assert [item["status"] for item in report["rows"][1]["write"]["proposal_progress"]] == [
        "committed", "needs_clarification"]


def test_file_cli_reads_utf8_stdin_and_files_and_preserves_completed_rows(tmp_path):
    command = [sys.executable, "-X", "utf8", str(Path(__file__).resolve().parents[1] / "scripts/next_batch.py"),
               "--data-dir", str(tmp_path / "workspace")]
    imported = subprocess.run(command + ["import"], input=(source_line("原文") + "\n!\n").encode("utf-8"),
                              capture_output=True)
    assert imported.returncode == 1, imported.stderr.decode("utf-8")
    assert json.loads(imported.stdout)["counts"] == {"executed": 1, "invalid_input": 1}
    outfile = tmp_path / "快照.jsonl"
    args = command + ["export", "--session", "甲", "--known-as-of", CUTOFF.isoformat()]
    subprocess.run(args + ["--output", str(outfile)], capture_output=True, check=True)
    contents = outfile.read_bytes()
    assert not contents.startswith(b"\xef\xbb\xbf") and contents.endswith(b"\n")
    assert json.loads(contents.decode("utf-8").splitlines()[1])["text"] == "我喜欢咖啡"
    stdout = subprocess.run(args, capture_output=True, check=True).stdout
    assert stdout == contents
    repeated = subprocess.run(command + ["import", "--input", str(outfile)], capture_output=True, check=True)
    receipt = json.loads(repeated.stdout)
    assert receipt["semantic_mode"] == "mock"
    assert receipt["counts"] == {"export_metadata": 1, "source_already_present": 1}
    assert BatchImportReport.model_validate_json(repeated.stdout).model_dump(mode="json") == receipt
    assert all(BatchFileLine.model_validate_json(line) for line in contents.splitlines())


def test_invalid_metadata_and_missing_cutoffs_are_receipted_as_invalid(tmp_path):
    client = client_for(build_backend(tmp_path / "memory.sqlite3"))
    metadata = json.loads(client.export_lines("甲", known_as_of=CUTOFF)[0])
    missing_cutoff = dict(metadata, request={"session_id": "甲"})
    unknown_field = dict(metadata, extra="not a metadata field")
    invalid = [{"format": metadata["format"], "kind": "browse_metadata"}, missing_cutoff, unknown_field]
    report = client.import_lines([*map(json.dumps, invalid), source_line("健康")])
    assert report["counts"] == {"invalid_input": 3, "executed": 1}
    assert [row["status"] for row in report["rows"][:3]] == ["invalid_input"] * 3


def test_cli_respects_an_active_servers_write_ownership(tmp_path):
    runtime = build_runtime(tmp_path / "memory.sqlite3")
    try:
        cli = Path(__file__).resolve().parents[1] / "scripts/next_batch.py"
        result = subprocess.run([sys.executable, "-X", "utf8", str(cli), "--data-dir", str(tmp_path), "import"],
                                input=source_line("争用").encode("utf-8"), capture_output=True)
        assert result.returncode == 1
        assert b"Another Next writer owns this workspace" in result.stderr
        with pytest.raises(KeyError):
            runtime["browse"].source("甲", "争用")
    finally:
        runtime["runs"].close()
