"""A corrected value can return later with a different evidentiary history."""

from datetime import datetime, timezone

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.semantic.mock import MockSemanticAdapter


def test_correct_reconfirm_and_restore_value_have_separate_direct_quotes(tmp_path):
    path = tmp_path / "deadline.sqlite3"
    messages = (
        ("initial", "星河项目的截止日期是2026-09-10。", "2026-09-10", "add", ("initial",)),
        ("correct", "星河项目的截止日期是2026-10-15，之前的日期有误。", "2026-10-15", "correction", ("correct",)),
        ("confirm", "星河项目的截止日期是2026-10-15，已经再次确认。", "2026-10-15", "merge", ("correct", "confirm")),
        ("restore", "星河项目的截止日期是2026-09-10，现更正回原来的日期。", "2026-09-10", "correction", ("restore",)),
    )
    requests = []
    for day, (sid, text, value, kind, direct) in enumerate(messages, start=1):
        instant = datetime(2026, 9, day, 8, tzinfo=timezone.utc)
        source = SourceMessage(session_id="project", source_id=sid, text=text, message_at=instant, known_at=instant)
        writer = WriteApplication(store=SQLiteStore(path), semantic=MockSemanticAdapter(), clock=lambda: instant)
        result = writer.remember(source)
        assert result.status == "completed"
        assert [change.kind for change in result.changes] == [kind]
        requests.append(QueryRequest(session_id="project", question="截止日期是什么？",
                                     known_as_of=instant, reference_at=instant))

    store = SQLiteStore(path)
    query = QueryApplication(store=store, semantic=MockSemanticAdapter())
    browse = BrowseApplication(store=store)
    expected_lineage = []
    for request, (sid, text, value, kind, direct) in zip(requests, messages, strict=True):
        expected_lineage.append(sid)
        answer = query.ask(request)
        record, = answer.evidence.records
        assert answer.status == "supported" and value in answer.text
        assert answer.source_citations == direct
        assert record.source_ids == tuple(expected_lineage)
        assert tuple(s.source_id for s in record.direct_support) == direct
        history = browse.versions("project", record.memory_id, known_as_of=request.known_as_of)
        current = history[-1]
        assert current.kind == kind and current.source_ids == tuple(expected_lineage)
        assert current.source_quote.source_id == sid
        assert text[current.source_quote.start:current.source_quote.end] == current.source_quote.text == value
        assert current.previous_version_id == (history[-2].version_id if len(history) > 1 else None)
        for support in record.direct_support:
            source = browse.source("project", support.source_id, known_as_of=request.known_as_of)
            assert support.quote.text == source.text[support.quote.start:support.quote.end] == value
