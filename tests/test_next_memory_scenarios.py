"""Memory adoption, sources and queries across a reopened SQLite database."""

from datetime import datetime, timezone

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.retrieval.contracts import QueryBinding, QueryNeed
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter, RecordedResponseAdapter


SESSION = "memory-scenarios"


def at(day):
    return datetime(2026, 11, day, 8, tzinfo=timezone.utc)


def remember(store, sid, day, text, *contents, intent=None):
    """Supply the extracted propositions without giving M any target IDs."""
    source = SourceMessage(source_id=sid, session_id=SESSION, text=text, message_at=at(day), known_at=at(day))
    quote = SourceQuote(source_id=sid, start=0, end=len(text), text=text)
    proposals = tuple(
        MemoryProposal(proposal_id=f"{sid}:p{i}", source_id=sid, session_id=SESSION,
                       content=content, evidence=quote, raw_text=text, explicit_intent=intent)
        for i, content in enumerate(contents)
    )
    responses = {("extract", sid): MemoryProposalBatch(proposals=proposals)}
    responses.update({("compare", p.proposal_id): {"relation": "new"} for p in proposals})
    app = WriteApplication(store=store, semantic=RecordedResponseAdapter(responses), clock=lambda: at(day))
    result = app.remember(source)
    assert result.status == "completed", result.deferred
    return result


class QueryFixture(MockSemanticAdapter):
    """Bind all visible versions for the requested relation; A qualifies their scope."""

    def __init__(self, need):
        self.need = need

    def interpret(self, question, *, reference_at):
        return self.need

    def bind(self, question, need, candidates):
        return QueryBinding(direct_version_ids=tuple(
            row.current_version_id for row in candidates if row.content.relation == need.relation))


def ask(store, question, need, *, known_as_of=None):
    result = QueryApplication(store=store, semantic=QueryFixture(need)).ask(
        QueryRequest(session_id=SESSION, question=question, reference_at=at(25), known_as_of=known_as_of))
    assert result.status == "supported", result.evidence.gaps
    return result


def tool(project, purpose_key, purpose):
    return MemoryContent(subject="我", relation="使用", object="Rust", object_type="programming_language",
                         context=(("project", project), (purpose_key, purpose)))


@pytest.mark.parametrize("second_key", ["用途", "purpose"])
def test_repeated_project_tool_adds_a_source_visible_after_reopen(tmp_path, second_key):
    path = tmp_path / "source-aggregation.db"
    store = SQLiteStore(path)
    first = remember(store, "first", 1, "我在灯塔项目用 Rust 写采集器。", tool("灯塔", "usage", "写采集器"))
    again = remember(store, "again", 8, "写灯塔的采集器时，我仍然用 Rust。", tool("灯塔", second_key, "写采集器"))

    assert [change.kind for change in again.changes] == ["merge"]
    assert again.commits[0].memory_ids == first.commits[0].memory_ids
    browse = BrowseApplication(store=SQLiteStore(path))
    record, = browse.browse(BrowseRequest(session_id=SESSION)).records
    assert record.source_ids == ("first", "again")
    assert [version.kind for version in browse.versions(SESSION, record.memory_id)] == ["add", "merge"]
    earlier, = browse.browse(BrowseRequest(session_id=SESSION, known_as_of=at(2))).records
    assert earlier.source_ids == ("first",)
    for run in (first, again):
        assert browse.source(SESSION, run.source.source_id) == run.source
        assert run.proposals[0].evidence.text == run.source.text
    assert dict(again.proposals[0].content.context)[second_key] == "写采集器"


def test_scope_purpose_and_independent_responsibility_survive_query(tmp_path):
    path = tmp_path / "project-scope.db"
    store = SQLiteStore(path)
    remember(store, "collector", 1, "灯塔项目里我用 Rust 写采集器。", tool("灯塔", "usage", "写采集器"))
    remember(store, "compiler", 2, "灯塔项目里我还用 Rust 写编译器。", tool("灯塔", "purpose", "写编译器"))
    remember(store, "other", 3, "潮汐项目中我用 Rust 写采集器，我在该项目只负责部署。",
             tool("潮汐", "用途", "写采集器"),
             MemoryContent(subject="我", relation="仅负责", object="部署", context=(("project", "潮汐"),)))

    reopened = SQLiteStore(path)
    records = BrowseApplication(store=reopened).browse(BrowseRequest(session_id=SESSION)).records
    assert len(records) == 4
    tools = ask(reopened, "灯塔项目有哪些 Rust 用途？", QueryNeed(
        subject="我", relation="使用", context=(("project", "灯塔"),), wants_list=True))
    assert len(tools.memory_citations) == 2
    assert {record.content.object for record in tools.evidence.records} == {"Rust"}
    assert set(tools.source_citations) == {"collector", "compiler"}
    collector = ask(reopened, "我用什么给灯塔项目写采集器？", QueryNeed(
        subject="我", relation="使用", context=(("project", "灯塔"), ("用途", "写采集器"))))
    assert [r.content.object for r in collector.evidence.records] == ["Rust"]
    assert collector.source_citations == ("collector",)
    responsibility = ask(reopened, "我在潮汐项目只负责什么？", QueryNeed(
        subject="我", relation="仅负责", context=(("project", "潮汐"),)))
    assert [r.content.object for r in responsibility.evidence.records] == ["部署"]
    assert responsibility.source_citations == ("other",)


def test_withdraw_one_trip_without_erasing_the_other_or_past_knowledge(tmp_path):
    path = tmp_path / "trip-history.db"
    store = SQLiteStore(path)
    wuhan = MemoryContent(subject="我", relation="出差到", object="武汉", modality="plan")
    suzhou = wuhan.model_copy(update={"object": "苏州"})
    trip = remember(store, "wuhan", 1, "我计划去武汉出差。", wuhan)
    remember(store, "suzhou", 2, "我另外还计划去苏州出差。", suzhou)
    withdrawn = remember(store, "cancel", 10, "我取消去武汉的出差计划。", wuhan, intent="withdraw")
    assert [change.kind for change in withdrawn.changes] == ["withdraw"]
    assert withdrawn.commits[0].memory_ids == trip.commits[0].memory_ids

    reopened = SQLiteStore(path)
    need = QueryNeed(subject="我", relation="出差到", modality="plan", wants_list=True)
    earlier = ask(reopened, "我当时有哪些出差计划？", need, known_as_of=at(4))
    latest = ask(reopened, "我现在有哪些出差计划？", need)
    assert {r.content.object for r in earlier.evidence.records} == {"武汉", "苏州"}
    assert set(earlier.source_citations) == {"wuhan", "suzhou"}
    assert [r.content.object for r in latest.evidence.records] == ["苏州"]
    assert latest.source_citations == ("suzhou",)

    browse = BrowseApplication(store=reopened)
    memory_id, = trip.commits[0].memory_ids
    original, cancellation = browse.versions(SESSION, memory_id)
    assert cancellation.kind == "withdraw" and cancellation.previous_version_id == original.version_id
    assert cancellation.source_ids == ("wuhan", "cancel")
    assert cancellation.content == original.content
    assert browse.versions(SESSION, memory_id, known_as_of=at(4)) == (original,)
    assert browse.source(SESSION, "cancel") == withdrawn.source
    with pytest.raises(KeyError):
        browse.source(SESSION, "cancel", known_as_of=at(4))
