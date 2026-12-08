"""Undirected graph recall operates on committed, scoped versions before binding."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.graph.paths import expand_recall_neighbors
from temporal_memory_next.memory.models import (
    MemoryContent, MemorySnapshot, MemoryVersion, MemoryView, SourceMessage, SourceSupport,
)
from temporal_memory_next.retrieval.contracts import QueryBinding, QueryNeed
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.mock import MockSemanticAdapter


AT = datetime(2025, 1, 12, tzinfo=timezone.utc)
PERSON = "冯浩然"


def row(vid, subject, obj, *, sid=None, context=()):
    return MemoryView(memory_id=f"m-{vid}", current_version_id=vid, recorded_at=AT,
                      source_ids=(sid or vid,), content=MemoryContent(
                          subject=subject, relation="记录", object=obj, context=context))


def ids(rows):
    return [r.current_version_id for r in rows]


def test_recall_expands_same_event_and_bidirectional_entities_without_crossing_hubs():
    seed = row("seed", PERSON, "血脂偏高", sid="体检")
    same_event = row("z", PERSON, "重启饮食记录", sid="体检")
    reverse = row("b", "报告", "血脂偏高", context=(("project", "随访"),))
    by_project = row("a", "随访", "代谢科")
    third = row("third", "专家", "代谢科")
    historical_source = row("historical", PERSON, "旧值").model_copy(update={
        "source_ids": ("体检", "other"), "direct_support": (SourceSupport(source_id="other"),)})
    noise = [row(str(i), PERSON, f"干扰{i}") for i in range(60)]
    pool = (third, reverse, seed, by_project, same_event, historical_source, *noise)
    assert ids(expand_recall_neighbors((seed,), pool)) == ["z", "b", "a"]
    assert ids(expand_recall_neighbors((seed,), reversed(pool), max_hops=1)) == ["z", "b"]
    assert ids(expand_recall_neighbors((seed,), pool, max_extra=1)) == ["z"]


def test_expansion_respects_query_subject_and_ignores_seeds_outside_pool():
    one, two = row("one", PERSON, "训练"), row("two", PERSON, "体检")
    first_person = row("first", "我", "训练")
    unrelated = row("unrelated", "我", "出差")
    pool = (one, two, first_person, unrelated)
    assert ids(expand_recall_neighbors((one,), pool, excluded_entities=(PERSON,))) == ["first"]
    assert expand_recall_neighbors((two,), (one, first_person)) == ()


def test_overlapping_neighbors_only_spend_the_budget_on_new_versions():
    pool = tuple(row(f"{i:03}", PERSON, f"事项{i}", sid="one-event") for i in range(80))
    need = QueryNeed(subject=PERSON, relation="记录")
    candidates = MemoryRetriever(candidate_limit=50).recall(need, pool)
    merged = QueryApplication._expand_recall(need, pool, candidates)
    assert merged.candidates == pool[:70]
    assert len(merged.scores) == merged.coverage.returned_count == 70
    assert merged.coverage.truncated and not merged.coverage.enumeration_complete
    assert merged.coverage.matched_count is None
    assert merged.coverage.reason == "open_candidate_recall+graph_expand"


class BindAll(MockSemanticAdapter):
    def interpret(self, question, *, reference_at):
        return QueryNeed(subject=PERSON, relation="记录", object="血脂偏高", context=(("地点", "长沙"),))

    def bind(self, question, need, candidates):
        return QueryBinding(direct_version_ids=tuple(ids(candidates)))


@pytest.mark.parametrize("use_graph", [False, True])
def test_query_recall_ablation_obeys_knowledge_cutoff_and_explicit_context(use_graph):
    local = (("地点", "长沙"),)
    records = (row("seed", PERSON, "血脂偏高", sid="checkup", context=local),
               row("diet", PERSON, "重启饮食记录", sid="checkup", context=local),
               row("reverse", "体检报告", "血脂偏高", context=local),
               row("two-hop", "医院", "体检报告", context=local),
               row("outside", PERSON, "异地建议", sid="checkup", context=(("地点", "深圳"),)),
               row("later", "复诊", "血脂偏高", context=local))
    tomorrow = AT + timedelta(days=1)
    sources = []
    for sid in sorted({r.source_ids[0] for r in records}):
        at = tomorrow if sid == "later" else AT
        sources.append(SourceMessage(source_id=sid, session_id="s", text=sid, message_at=at, known_at=at))
    versions = [MemoryVersion(version_id=r.current_version_id, memory_id=r.memory_id, content=r.content,
                              revision=1, kind="add", source_ids=r.source_ids, recorded_at=AT) for r in records]
    # The later version also shares a supporting source with the seed, once both sources are visible.
    versions.append(versions[-1].model_copy(update={
        "version_id": "later-merge", "kind": "merge", "revision": 2, "recorded_at": tomorrow,
        "previous_version_id": "later", "source_ids": ("later", "checkup")}))
    snapshot = MemorySnapshot(sources=tuple(sources), versions=tuple(versions))
    store = SimpleNamespace(read_snapshot=lambda session: snapshot)
    app = QueryApplication(store=store, semantic=BindAll(), retriever=MemoryRetriever(candidate_limit=1),
                           use_graph=use_graph)
    stages = {}

    def capture(stage, status, artifacts, **kwargs):
        if status == "completed":
            stages[stage] = artifacts

    for cutoff in (AT, tomorrow):
        result = app.ask(QueryRequest(session_id="s", question="回忆体检。", reference_at=cutoff, known_as_of=cutoff),
                         on_stage=capture)
        expected = ["seed"]
        if use_graph:
            expected += ["diet", "reverse", "two-hop"] if cutoff == AT else [
                "diet", "later-merge", "reverse", "two-hop"]
        assert list(stages["retrieval"]) == expected
        assert list(stages["binding"]) == expected
        assert set(ids(result.evidence.records)) == set(expected)
        assert result.evidence.coverage.truncated is (not use_graph)
        assert result.evidence.coverage.matched_count == (len(expected) if use_graph else None)
        assert result.evidence.coverage.reason == (
            "context_scoped_recall+graph_expand" if use_graph else "semantic_version_binding")

