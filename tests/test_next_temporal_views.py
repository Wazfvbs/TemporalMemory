"""Batch 2: source knowledge, revision views and shared temporal qualification.

These are constructed domain proposals, not an extraction-accuracy benchmark.
"""

from datetime import date, datetime, timedelta, timezone
import ast
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.api import create_app
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.graph.paths import find_qualified_paths
from temporal_memory_next.graph.projection import entity_node_id, project
from temporal_memory_next.memory.models import (
    MemoryChange, MemoryChangeSet, MemoryContent, MemoryProposal, SourceMessage, SourceQuote,
)
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.contracts import QueryNeed
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope, TimeAnnotation
from temporal_memory_next.temporal.qualify import qualify, qualify_path


UTC = timezone.utc
BASE = datetime(2026, 1, 1, 12, tzinfo=UTC)
IMPORTED = datetime(2026, 11, 5, 12, tzinfo=UTC)


def at(day):
    return BASE + timedelta(days=day)


def annotation(start=None, end=None, **kwargs):
    return TimeAnnotation(valid_from=date.fromisoformat(start) if start else None,
                          valid_to=date.fromisoformat(end) if end else None, **kwargs)


def scope(day=None, cutoff=None):
    return QueryTimeScope(mode="strict_history" if day else "latest_known", reference_at=IMPORTED,
                          valid_on=date.fromisoformat(day) if day else None, known_as_of=cutoff)


def put(store, sid, value, *, known=0, kind="add", target=None, time=None,
        subject="我", relation="居住", session="s", recorded=IMPORTED):
    src = SourceMessage(source_id=sid, session_id=session, text=f"{subject}{relation}{value}",
                        message_at=at(0), known_at=at(known))
    proposal = MemoryProposal(
        proposal_id=sid, session_id=session, source_id=sid, raw_text=src.text,
        evidence=SourceQuote(source_id=sid, start=0, end=len(src.text), text=src.text),
        content=MemoryContent(subject=subject, relation=relation, object=value,
                              time=time or TimeAnnotation()),
    )
    store.save_source(src)
    change = MemoryChange(kind=kind, session_id=session, proposal=proposal,
                          target_memory_id=target, reason="domain fixture", recorded_at=recorded)
    return store.commit(MemoryChangeSet(changes=(change,), source_id=sid, session_id=session))


class FixedSemantic(MockSemanticAdapter):
    def __init__(self, need=None):
        self.need = need or QueryNeed(relation="居住", wants_list=True)
        self.answer_evidence = ()
        self.answer_context = None

    def interpret(self, question, *, reference_at):
        return self.need

    def answer(self, question, context):
        self.answer_context = context
        self.answer_evidence = context.facts
        return super().answer(question, context)


def ask(store, cutoff=None, day=None, semantic=None):
    semantic = semantic or FixedSemantic(QueryNeed(
        relation="居住", wants_list=True, mode="strict_history" if day else "latest_known",
        valid_on=date.fromisoformat(day) if day else None,
    ))
    return QueryApplication(store=store, semantic=semantic).ask(QueryRequest(
        session_id="s", question="查询记录", reference_at=IMPORTED, known_as_of=cutoff,
    ))


@pytest.fixture
def store(tmp_path):
    return SQLiteStore(tmp_path / "history.sqlite3")


@pytest.mark.parametrize("time,day,expected", [
    (annotation("2026-01-01"), "2026-06-01", "unknown"),
    (annotation("2026-01-01"), "2026-01-01", "supported"),
    (annotation(end="2026-01-31"), "2026-01-10", "unknown"),
    (annotation(end="2026-01-31"), "2026-01-31", "supported"),
    (annotation("2026-01-01", "2026-01-31"), "2026-01-01", "supported"),
    (annotation("2026-01-01", "2026-01-31"), "2026-01-31", "supported"),
    (annotation("2026-01-01", "2026-01-31"), "2025-12-31", "not_applicable"),
    (annotation("2026-01-01", "2026-01-31"), "2026-02-01", "not_applicable"),
    (annotation(observed_at=BASE), "2026-01-01", "unknown"),
    (annotation("2026-01-01", "2026-01-31", uncertainty="uncertain_interval"), "2026-01-15", "unknown"),
])
def test_strict_time_requires_explicit_validity(time, day, expected):
    assert qualify(time, scope(day)).status == expected


def test_ordinary_recall_does_not_require_dates():
    assert qualify(TimeAnnotation(), scope()).status == "supported"


def test_correction_restores_old_version_at_old_knowledge_cutoff(store):
    first = put(store, "e1", "南京")
    mid = first.memory_ids[0]
    put(store, "e2", "苏州", known=10, kind="correction", target=mid)
    before = ask(store, at(5))
    after = ask(store, at(10))
    assert [r.content.object for r in before.evidence.records] == ["南京"]
    assert before.evidence.records[0].current_version_id == first.version_ids[0]
    assert before.evidence.records[0].source_ids == ("e1",)
    assert "苏州" not in before.model_dump_json()
    assert [r.content.object for r in after.evidence.records] == ["苏州"]
    assert len(store.versions(mid)) == 2


def test_actual_import_clock_cannot_replace_source_knowledge_time(store):
    put(store, "known-before-import", "南京", known=0, recorded=IMPORTED)
    assert ask(store, at(0)).status == "supported"
    put(store, "future-source", "未来地点", known=20, recorded=at(-20))
    assert "未来地点" not in ask(store, at(5)).model_dump_json()


def test_future_sources_are_absent_before_retrieval_answer_and_graph(store):
    put(store, "future", "未来秘密地点", known=20)

    class InspectingRetriever(MemoryRetriever):
        inputs = None

        def recall(self, need, records):
            self.inputs = records
            return super().recall(need, records)

    semantic, retriever, events = FixedSemantic(), InspectingRetriever(), []
    result = QueryApplication(store=store, semantic=semantic, retriever=retriever).ask(
        QueryRequest(session_id="s", question="我在哪里", reference_at=IMPORTED, known_as_of=at(5)),
        on_stage=lambda *event, **details: events.append(event),
    )
    assert retriever.inputs == semantic.answer_evidence == ()
    assert result.evidence.records == result.evidence.witnesses == result.evidence.qualifications == ()
    assert result.evidence.coverage.visible_count == 0
    assert next(event[2] for event in events if event[0] == "retrieval") == ()
    association = ask(store, at(5), semantic=FixedSemantic(QueryNeed(wants_association=True)))
    assert association.evidence.paths == association.evidence.path_qualifications == ()
    assert "未来秘密地点" not in association.model_dump_json()


def test_knowledge_cutoff_is_explicit_not_fabricated_from_reference_clock(store):
    put(store, "later", "南京", known=20)
    result = QueryApplication(store=store, semantic=FixedSemantic()).ask(QueryRequest(
        session_id="s", question="回忆", reference_at=at(0),
    ))
    assert result.status == "supported"
    assert result.evidence.known_as_of is None


@pytest.mark.parametrize("kind", ["merge", "correction", "state_change", "withdraw"])
def test_full_import_with_cutoff_equals_prefix_replay(tmp_path, kind):
    prefix, full = [SQLiteStore(tmp_path / f"{name}.sqlite3") for name in ("prefix", "full")]
    for db in (prefix, full):
        put(db, "e1", "南京")
    mid = full.snapshot("s")[0].memory_id
    put(full, "e2", "苏州" if kind in ("correction", "state_change") else "南京",
        known=10, kind=kind, target=mid)
    assert ask(prefix, at(5)) == ask(full, at(5))


def test_merge_does_not_leak_future_source_provenance(store):
    first = put(store, "e1", "南京")
    put(store, "e2", "南京", known=10, kind="merge", target=first.memory_ids[0])
    old = ask(store, at(0)).evidence.records[0]
    new = ask(store, at(10)).evidence.records[0]
    assert old.source_ids == ("e1",)
    assert new.source_ids == ("e1", "e2")
    assert len(old.version_ids) == 1 and len(new.version_ids) == 2


def test_withdrawal_removes_current_view_but_old_cutoff_remains_readable(store):
    first = put(store, "e1", "南京")
    put(store, "e2", "南京", known=10, kind="withdraw", target=first.memory_ids[0])
    assert ask(store).evidence.records == ask(store).evidence.witnesses == ()
    assert ask(store, at(5)).evidence.records[0].content.object == "南京"
    browse = BrowseApplication(store=store)
    assert browse.browse(BrowseRequest(session_id="s")).records == ()
    assert len(browse.browse(BrowseRequest(session_id="s", known_as_of=at(5))).records) == 1


def test_merge_alone_does_not_resurrect_withdrawn_memory(store):
    first = put(store, "e1", "南京")
    put(store, "e2", "南京", known=5, kind="withdraw", target=first.memory_ids[0])
    put(store, "e3", "南京", known=10, kind="merge", target=first.memory_ids[0])
    assert ask(store).evidence.records == ()


def test_state_change_retains_history_without_inventing_old_end(store):
    original = annotation("2026-01-01", observed_at=BASE, uncertainty="unknown_boundary")
    first = put(store, "e1", "南京", time=original)
    put(store, "e2", "苏州", known=20, kind="state_change", target=first.memory_ids[0],
        time=annotation(observed_at=at(20)))
    latest = ask(store)
    assert [r.content.object for r in latest.evidence.records] == ["苏州"]
    history = ask(store, day="2026-01-10")
    assert history.status == "unknown"
    assert {r.content.object for r in history.evidence.witnesses} == {"南京", "苏州"}
    assert store.versions(first.memory_ids[0])[0].content.time == original
    assert all(r.content.time.valid_to is None for r in history.evidence.witnesses)


def test_explicit_state_intervals_and_graph_refer_to_exact_versions(store):
    first = put(store, "e1", "南京", time=annotation("2026-01-01", "2026-01-10"))
    second = put(store, "e2", "苏州", known=20, kind="state_change", target=first.memory_ids[0],
                 time=annotation("2026-01-11", "2026-01-31"))
    result = ask(store, day="2026-01-05")
    assert [r.content.object for r in result.evidence.records] == ["南京"]
    selected = MemoryService().select_view(store.read_snapshot("s"), scope("2026-01-05"))
    graph = project(selected)
    assert len({edge.edge_id for edge in graph.edges}) == 2
    assert {edge.version_id for edge in graph.edges} == {*first.version_ids, *second.version_ids}
    paths = find_qualified_paths(graph, selected, scope("2026-01-05"), start=entity_node_id("我"), max_hops=1)
    assert {path.version_ids[0]: q.status for path, q in paths} == {
        first.version_ids[0]: "supported", second.version_ids[0]: "not_applicable",
    }


def test_overlapping_state_assertions_are_not_silently_resolved(store):
    interval = annotation("2026-01-01", "2026-01-31")
    first = put(store, "e1", "南京", time=interval)
    put(store, "e2", "苏州", known=20, kind="state_change", target=first.memory_ids[0], time=interval)
    result = ask(store, day="2026-01-15")
    assert result.status == "conflicting"
    assert "overlapping_state_versions" in result.evidence.gaps


def test_late_correction_changes_current_understanding_of_past_only(store):
    first = put(store, "e1", "南京", time=annotation("2026-01-01", "2026-01-31"))
    put(store, "late", "苏州", known=40, kind="correction", target=first.memory_ids[0],
        time=annotation("2026-01-01", "2026-01-31"))
    assert ask(store, at(20), "2026-01-15").evidence.records[0].content.object == "南京"
    assert ask(store, at(40), "2026-01-15").evidence.records[0].content.object == "苏州"


def test_timezone_equivalent_cutoffs_and_inclusive_boundary(store):
    put(store, "e1", "南京")
    same_instant = BASE.astimezone(timezone(timedelta(hours=8)))
    assert ask(store, BASE).evidence.records == ask(store, same_instant).evidence.records
    assert not ask(store, BASE - timedelta(microseconds=1)).evidence.records


def test_unavailable_revision_dependency_cannot_be_bypassed(store):
    first = put(store, "original", "南京", known=20)
    put(store, "correction", "苏州", known=10, kind="correction", target=first.memory_ids[0])
    assert ask(store, at(15)).evidence.coverage.visible_count == 0
    assert ask(store, at(20)).evidence.records[0].content.object == "苏州"


def test_snapshot_is_session_scoped_and_detached_from_database(store):
    put(store, "ours", "南京")
    snapshot = store.read_snapshot("s")
    put(store, "other", "别人的地点", session="other")
    assert store.read_snapshot("s") == snapshot
    # The pure domain selector operates after the database connection is gone.
    result = MemoryService().select_view(snapshot, scope(cutoff=BASE))
    assert [r.content.object for r in result] == ["南京"]


def test_correction_of_latest_state_does_not_erase_earlier_state_segment(store):
    first = put(store, "e1", "南京", time=annotation("2026-01-01", "2026-01-10"))
    put(store, "e2", "苏州", known=10, kind="state_change", target=first.memory_ids[0],
        time=annotation("2026-01-11", "2026-01-31"))
    put(store, "e3", "杭州", known=20, kind="correction", target=first.memory_ids[0],
        time=annotation("2026-01-11", "2026-01-31"))
    assert ask(store, day="2026-01-05").evidence.records[0].content.object == "南京"
    assert ask(store, day="2026-01-15").evidence.records[0].content.object == "杭州"
    assert ask(store, cutoff=at(15), day="2026-01-15").evidence.records[0].content.object == "苏州"


@pytest.mark.parametrize("second,strict", [
    (annotation("2026-02-01", "2026-02-28"), "not_applicable"),
    (annotation("2026-01-15", "2026-02-28"), "supported"),
    (annotation(observed_at=BASE), "unknown"),
])
def test_known_association_and_same_day_temporal_compatibility(second, strict):
    times = (annotation("2026-01-01", "2026-01-31"), second)
    result = qualify_path(times, scope())
    assert (result.status, result.reason) == ("supported", "known_association_only")
    assert qualify_path(times, scope("2026-01-15")).status == strict


def test_impossible_path_edge_takes_precedence_over_unknown_edge():
    times = (TimeAnnotation(), annotation("2026-02-01", "2026-02-28"))
    assert qualify_path(times, scope("2026-01-15")).status == "not_applicable"
    assert qualify_path((), scope()).status == "unknown"


def test_association_cannot_fall_back_to_unconnected_direct_fact(store):
    put(store, "e1", "项目甲", relation="参与", time=annotation("2026-01-01", "2026-01-31"))
    put(store, "e2", "Go", subject="项目甲", relation="使用", time=annotation("2026-02-01", "2026-02-28"))
    semantic = FixedSemantic(QueryNeed(subject="我", object="Go", wants_association=True,
                                       mode="strict_history", valid_on=date(2026, 1, 15)))
    result = ask(store, semantic=semantic)
    assert result.status == "unknown"
    assert not result.evidence.records
    assert result.evidence.path_qualifications[0].reason == "path_contains_inapplicable_fact"


def test_uncertain_association_remains_explainable_with_known_witnesses(store):
    put(store, "e1", "项目甲", relation="参与")
    put(store, "e2", "Go", subject="项目甲", relation="使用")
    semantic = FixedSemantic(QueryNeed(subject="我", object="Go", wants_association=True,
                                       mode="strict_history", valid_on=date(2026, 1, 15)))
    result = ask(store, semantic=semantic)
    assert result.status == "unknown"
    assert result.evidence.gaps == ("path_time_not_proven",)
    assert len(result.evidence.witnesses) == 2
    assert semantic.answer_evidence == ()
    assert semantic.answer_context.witnesses == result.evidence.witnesses
    assert semantic.answer_context.gaps == ("path_time_not_proven",)
    assert semantic.answer_context.paths == result.evidence.paths


def test_api_browse_graph_and_query_share_knowledge_view(store):
    first = put(store, "e1", "南京")
    put(store, "e2", "苏州", known=10, kind="correction", target=first.memory_ids[0])
    with TestClient(create_app(store.path, semantic=FixedSemantic())) as client:
        # Domain fixtures populate the memory store, not the HTTP session registry.
        assert client.post("/api/rebuild/sessions", json={"session_id": "s"}).status_code == 200
        params = {"known_as_of": at(5).isoformat()}
        memories = client.get("/api/rebuild/sessions/s/memories", params=params)
        graph = client.get("/api/rebuild/sessions/s/graph", params=params)
        query = client.post("/api/rebuild/sessions/s/queries", json={
            "question": "我住哪里", "reference_at": IMPORTED.isoformat(), **params,
        })
        assert memories.status_code == graph.status_code == query.status_code == 200
        record = memories.json()["records"][0]
        assert query.json()["result"]["evidence"]["records"][0] == record
        assert graph.json()["graph"]["edges"][0]["version_id"] == record["current_version_id"]
        assert "苏州" not in graph.text
        assert client.get("/api/rebuild/sessions/s/graph", params={"known_as_of": "2026-01-01T12:00:00"}).status_code == 422


def test_new_write_does_not_merge_into_a_withdrawn_view(store):
    first = put(store, "e1", "Python", relation="喜欢")
    put(store, "e2", "Python", known=10, relation="喜欢", kind="withdraw", target=first.memory_ids[0])

    class Inspect(MockSemanticAdapter):
        def compare(self, proposal, candidates):
            assert candidates == ()
            return super().compare(proposal, candidates)

    source = SourceMessage(source_id="e3", session_id="s", text="我喜欢 Python",
                           message_at=at(20), known_at=at(20))
    result = WriteApplication(store=store, semantic=Inspect()).remember(source)
    assert result.changes[0].kind == "add"


def test_temporal_module_has_no_memory_or_adapter_imports():
    root = Path(__file__).resolve().parents[1] / "src/temporal_memory_next/temporal"
    for path in root.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not any(name.startswith(("temporal_memory_next.memory", "temporal_memory_next.adapters")) for name in names)
