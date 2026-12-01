"""Ask the same scoped questions of a specified SQLite snapshot and a Mock-written one."""

from datetime import datetime, timezone

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import (
    MemoryChange, MemoryChangeSet, MemoryContent, MemoryProposal, SourceMessage, SourceQuote,
)
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.mock import MockSemanticAdapter


SESSION = "project-query-pair"
# The snapshot declares the expected facts. The dialogue route receives only the source text.
MESSAGES = (
    ("north", 1, "我在灯塔北区项目中使用 Rust。", "灯塔北区项目", "Rust"),
    ("collector", 1, "我在灯塔项目中使用 Go。", "灯塔项目", "Go"),
    ("analysis", 4, "我在灯塔项目中使用 Python。", "灯塔项目", "Python"),
)


def clock(day):
    return datetime(2026, 11, day, 12, tzinfo=timezone.utc)


def seed_snapshot_fact(store, source, project, tool):
    start = source.text.index(tool)
    proposal = MemoryProposal(
        proposal_id=f"{source.source_id}:p0", session_id=source.session_id, source_id=source.source_id,
        content=MemoryContent(subject="我", relation="使用", object=tool, object_type="programming_language",
                              context=(("project", project),)),
        evidence=SourceQuote(source_id=source.source_id, start=start, end=start + len(tool), text=tool),
        raw_text=source.text,
    )
    change = MemoryChange(kind="add", session_id=source.session_id, proposal=proposal,
                          reason="specified_snapshot", recorded_at=source.known_at)
    store.save_source(source)
    store.commit(MemoryChangeSet(source_id=source.source_id, session_id=source.session_id, changes=(change,)))


@pytest.fixture(params=["snapshot", "dialogue"])
def query_app(tmp_path, request):
    path = tmp_path / "projects.db"
    store = SQLiteStore(path)
    for source_id, day, text, project, tool in MESSAGES:
        source = SourceMessage(source_id=source_id, session_id=SESSION, text=text,
                               message_at=clock(day), known_at=clock(day))
        if request.param == "snapshot":
            seed_snapshot_fact(store, source, project, tool)
        else:
            app = WriteApplication(store=store, semantic=MockSemanticAdapter(), clock=lambda: source.known_at)
            result = app.remember(source)
            assert [change.kind for change in result.changes] == ["add"]
            assert result.status == "completed"
    return QueryApplication(store=SQLiteStore(path), semantic=MockSemanticAdapter(),
                            retriever=MemoryRetriever(candidate_limit=1))


@pytest.mark.parametrize(("question", "cutoff", "expected", "source_ids"), [
    ("我在灯塔项目使用的工具是哪一种？", clock(2), {"Go"}, {"collector"}),
    ("我在灯塔项目使用哪些工具？", None, {"Go", "Python"}, {"collector", "analysis"}),
    ("我在灯塔南区项目使用哪些工具？", None, set(), set()),
], ids=["single-before-late-evidence", "list-after-late-evidence", "similar-project-without-evidence"])
def test_scoped_question_on_both_input_paths(query_app, question, cutoff, expected, source_ids):
    recalled = []

    def on_stage(name, status, artifacts, **_):
        if name == "retrieval" and status == "completed":
            recalled.extend(artifacts)

    result = query_app.ask(QueryRequest(session_id=SESSION, question=question,
                                        reference_at=clock(6), known_as_of=cutoff), on_stage=on_stage)
    assert result.status == ("supported" if expected else "unknown")
    assert result.answer_mode == "model" and result.answer_error is None  # Mock answered; no fallback.
    assert result.evidence.known_as_of == cutoff
    assert {record.content.object for record in result.evidence.records} == expected
    assert set(result.source_citations) == source_ids
    assert {source.text for source in result.evidence.provenance_sources} == {
        text for sid, _, text, _, _ in MESSAGES if sid in source_ids
    }
    assert {tool for _, _, _, _, tool in MESSAGES if tool in result.text} == expected
    assert set(recalled) == set(result.version_citations)
    assert len(recalled) == len(expected)
