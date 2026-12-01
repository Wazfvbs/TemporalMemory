"""The direct query, projected edge and qualified path cite the same adopted value."""

from datetime import date, datetime, timezone

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.memory.models import MemoryChange, MemoryChangeSet, MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.retrieval.contracts import BoundPath, QueryBinding, QueryNeed
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


SESSION = "graph-support"
PROJECT = "借阅系统"
VALID = TimeAnnotation(valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31))


def at(day):
    return datetime(2026, 5, day, 8, tzinfo=timezone.utc)


def save_fact(store, sid, day, subject, relation, obj, *, old=None):
    text = f"{subject}的{relation}为{obj}。"
    source = SourceMessage(session_id=SESSION, source_id=sid, text=text, message_at=at(day), known_at=at(day))
    store.save_source(source)
    content = MemoryContent(subject=subject, relation=relation, object=obj, context=(("project", PROJECT),), time=VALID)
    proposal = MemoryProposal(proposal_id=f"{sid}:p0", session_id=SESSION, source_id=sid, raw_text=text,
                              evidence=SourceQuote(source_id=sid, start=0, end=len(text), text=text), content=content)
    change = MemoryChange(kind="correction" if old else "add", session_id=SESSION, proposal=proposal,
                          target_memory_id=old.memory_ids[0] if old else None,
                          expected_version_id=old.version_ids[0] if old else None,
                          reason="fixture", recorded_at=source.known_at)
    return store.commit(MemoryChangeSet(changes=(change,), source_id=sid, session_id=SESSION))


@pytest.mark.parametrize(("day", "direct_source", "deadline"), [
    (2, "old-date", "2026-09-10"),
    (4, "new-date", "2026-10-15"),
])
def test_revised_fact_sources_agree_in_browse_and_one_and_two_hop_queries(tmp_path, day, direct_source, deadline):
    path = tmp_path / "projects.db"
    store = SQLiteStore(path)
    member = save_fact(store, "membership", 1, "我", "参与", PROJECT)
    old_date = save_fact(store, "old-date", 1, PROJECT, "截止日", "2026-09-10")
    new_date = save_fact(store, "new-date", 3, PROJECT, "截止日", "2026-10-15", old=old_date)
    version = (old_date if day == 2 else new_date).version_ids[0]

    reopened = SQLiteStore(path)
    browse = BrowseApplication(store=reopened)
    result = browse.graph(BrowseRequest(session_id=SESSION, known_as_of=at(day)))
    deadline_edges = [edge for edge in result.graph.edges if edge.version_id == version]
    assert {e.relation for e in deadline_edges} == {"截止日", "context"}
    assert all(edge.source_ids == (direct_source,) for edge in deadline_edges)
    assert next(q.source_ids for q in result.qualifications if q.version_id == version) == (direct_source,)
    history = browse.versions(SESSION, old_date.memory_ids[0], known_as_of=at(day))
    assert history[-1].source_ids == (("old-date",) if day == 2 else ("old-date", "new-date"))

    class Query(MockSemanticAdapter):
        def interpret(self, question, *, reference_at):
            return QueryNeed(subject="我" if question == "两跳" else PROJECT, wants_association=question != "直查")

        def bind(self, question, need, candidates):
            if question == "直查":
                return QueryBinding(direct_version_ids=(version,))
            versions = (member.version_ids[0], version) if question == "两跳" else (version,)
            return QueryBinding(paths=(BoundPath(start=need.subject, target=deadline, version_ids=versions),))

    app = QueryApplication(store=reopened, semantic=Query())
    for question in ("直查", "一跳", "两跳"):
        answer = app.ask(QueryRequest(session_id=SESSION, question=question, reference_at=at(4), known_as_of=at(day)))
        expected = {direct_source, "membership"} if question == "两跳" else {direct_source}
        assert answer.status == "supported"
        assert set(answer.source_citations) == expected
        assert next(q.source_ids for q in answer.evidence.qualifications if q.version_id == version) == (direct_source,)
        if question != "直查":
            qualified_path, = answer.evidence.path_qualifications
            assert set(qualified_path.source_ids) == expected
