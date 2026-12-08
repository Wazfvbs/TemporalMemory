"""The four project identity decisions, through remember, reopened SQLite and ask."""

from datetime import date, datetime, timedelta, timezone

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.conditions import Conditional, ConditionProposition
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.retrieval.contracts import QueryNeed
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter, RecordedResponseAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


def at(day, hour=12):
    return datetime(2026, 6, day, hour, tzinfo=timezone(timedelta(hours=8)))


def tool(project, value):
    return MemoryContent(subject=project, relation="使用", object=value,
                         object_type="tool", context=(("project", project),))


def deployment(network):
    return Conditional(state="conditional", basis=f"{network}部署",
                       proposition=ConditionProposition(subject="部署", predicate="网络为", object=network,
                                                        polarity="affirmed"))


def alias(first, second, **qualifiers):
    return MemoryContent(subject=first, relation="project_alias", object=second,
                         object_type="project", **qualifiers)


def write(path, sid, text, known_at, content, *, session="owner", needs_confirmation=False):
    source = SourceMessage(source_id=sid, session_id=session, text=text, message_at=known_at, known_at=known_at)
    proposal = MemoryProposal(
        proposal_id=f"{sid}:p0", source_id=sid, session_id=session, raw_text=text, content=content,
        evidence=SourceQuote(source_id=sid, start=0, end=len(text), text=text),
    )
    semantic = RecordedResponseAdapter({
        ("extract", sid): MemoryProposalBatch(proposals=(proposal,)),
        ("compare", proposal.proposal_id): {"relation": "new"},
    })
    result = WriteApplication(store=SQLiteStore(path), semantic=semantic, clock=lambda: known_at).remember(source)
    if needs_confirmation:
        assert result.status == "needs_clarification" and not result.commits
        assert result.deferred[0].proposal == proposal
        assert SQLiteStore(path).source(sid) == source
        return None
    assert result.status == "completed", result.deferred
    commit, = result.commits
    version, = commit.version_ids
    return version


def ask(path, project, cutoff, *, session="owner", context=True, valid_on=None, condition=None):
    class ProjectQuestion(MockSemanticAdapter):
        def interpret(self, question, *, reference_at):
            return QueryNeed(subject=project, relation="使用", context=(("project", project),) if context else (),
                             mode="strict_history" if valid_on else "latest_known", valid_on=valid_on, condition=condition)

    question = f"{project}用什么工具？"
    if valid_on:
        question = f"{valid_on}，{question}"
    if condition:
        question = f"{condition.basis}时，{question}"
    result = QueryApplication(store=SQLiteStore(path), semantic=ProjectQuestion()).ask(QueryRequest(
        session_id=session, question=question, reference_at=at(4), known_as_of=cutoff))
    assert result.evidence.known_as_of == cutoff
    return result


def check_answer(answer, value, direct_sid, evidence):
    assert answer.status == "supported", answer.evidence.gaps
    assert answer.answer_mode == "model" and answer.answer_error is None
    assert value in answer.text
    record, = answer.evidence.records
    assert record.content.object == value
    assert record.source_ids == (direct_sid,)
    witness_ids = {w.current_version_id for w in answer.evidence.witnesses}
    assert witness_ids == set(evidence.values()) - {evidence[direct_sid]}
    assert {q.version_id for q in answer.evidence.qualifications if q.reason == "project_alias_support"} == witness_ids
    assert set(answer.version_citations) == set(evidence.values())
    assert set(answer.source_citations) == set(evidence)
    assert {s.source_id for s in answer.evidence.provenance_sources} == set(evidence)


def check_unknown(answer):
    assert answer.status == "unknown"
    assert not answer.evidence.records and not answer.version_citations and not answer.source_citations


@pytest.mark.parametrize("context", [True, False], ids=["project-scope", "project-subject"])
def test_a_explicit_identity_supports_query_without_rewriting_tool_source(tmp_path, context):
    path = tmp_path / "a.db"
    a1 = write(path, "A1", "星河-01项目也叫银帆。", at(1, 9), alias("星河-01项目", "银帆"))
    content = tool("银帆", "Go")
    if not context:
        # S can already express the project in subject without duplicating it in context.
        content = content.model_copy(update={"context": ()})
    a2 = write(path, "A2", "银帆使用 Go。", at(1, 10), content)
    check_answer(ask(path, "星河-01项目", at(1, 11), context=context), "Go", "A2", {"A1": a1, "A2": a2})
    check_answer(ask(path, "银帆", at(1, 11)), "Go", "A2", {"A2": a2})


def test_b_similar_project_names_remain_distinct(tmp_path):
    path = tmp_path / "b.db"
    b1 = write(path, "B1", "星河-01 用 Go。", at(1, 9), tool("星河-01", "Go"))
    b2 = write(path, "B2", "星河-01B 用 Rust。", at(1, 10), tool("星河-01B", "Rust"))
    check_answer(ask(path, "星河-01", at(1, 11)), "Go", "B1", {"B1": b1})
    check_answer(ask(path, "星河-01B", at(1, 11)), "Rust", "B2", {"B2": b2})


def test_known_project_subject_limits_binding_even_without_alias_declarations(tmp_path):
    path = tmp_path / "subject-only.db"
    chosen = write(path, "own", "星河-01 用 Go。", at(1, 9), tool("星河-01", "Go"))
    write(path, "other", "星河-01B 用 Rust。", at(1, 9), tool("星河-01B", "Rust"))

    class SubjectQuery(MockSemanticAdapter):
        def interpret(self, question, *, reference_at):
            return QueryNeed(subject="星河-01", relation="使用")

        def bind(self, question, need, candidates):
            assert [row.current_version_id for row in candidates] == [chosen]
            return super().bind(question, need, candidates)

    result = QueryApplication(store=SQLiteStore(path), semantic=SubjectQuery()).ask(
        QueryRequest(session_id="owner", question="星河-01用什么工具？", reference_at=at(2)))
    check_answer(result, "Go", "own", {"own": chosen})


def test_c_late_confirmation_changes_cross_name_lookup_at_knowledge_cutoff(tmp_path):
    path = tmp_path / "c.db"
    c1 = write(path, "C1", "北辰使用 Julia。", at(1, 9), tool("北辰", "Julia"))
    c2 = write(path, "C2", "我 1 号说的北辰就是晨星项目。", at(3, 9), alias("北辰", "晨星项目"))
    check_unknown(ask(path, "晨星项目", at(2)))
    check_answer(ask(path, "晨星项目", at(3)), "Julia", "C1", {"C1": c1, "C2": c2})
    for cutoff in (at(2), at(3)):
        check_answer(ask(path, "北辰", cutoff), "Julia", "C1", {"C1": c1})
    stored = next(v for v in SQLiteStore(path).read_snapshot("owner").versions if v.version_id == c1)
    assert stored.content == tool("北辰", "Julia")
    assert stored.source_ids == ("C1",)


def test_d_conflicting_identity_requests_clarification_only_for_cross_name_fact(tmp_path):
    path = tmp_path / "d.db"
    d1 = write(path, "D1", "银帆就是北辰。", at(1, 9), alias("银帆", "北辰"))
    d2 = write(path, "D2", "北辰用 Go。", at(1, 10), tool("北辰", "Go"))
    d3 = write(path, "D3", "银帆和北辰是两个项目。", at(2, 9), alias("银帆", "北辰", polarity="negated"))
    check_answer(ask(path, "银帆", at(1)), "Go", "D2", {"D1": d1, "D2": d2})
    conflict = ask(path, "银帆", at(2))
    assert conflict.status == "needs_clarification" and conflict.answer_mode == "clarification"
    assert not conflict.evidence.records and "Go" not in conflict.text
    assert set(conflict.source_citations) == {"D1", "D3"}
    assert set(conflict.version_citations) == {d1, d3}
    assert {w.current_version_id for w in conflict.evidence.witnesses} == {d1, d3}
    assert {q.version_id for q in conflict.evidence.qualifications if q.reason == "project_alias_conflict"} == {d1, d3}
    assert {source.source_id for source in conflict.evidence.provenance_sources} == {"D1", "D3"}
    check_answer(ask(path, "北辰", at(2)), "Go", "D2", {"D2": d2})


def test_identity_witness_must_be_visible_in_the_fact_session(tmp_path):
    path = tmp_path / "sessions.db"
    write(path, "A1", "星河-01项目也叫银帆。", at(1, 9), alias("星河-01项目", "银帆"), session="first")
    version = write(path, "X2", "银帆使用 Go。", at(1, 10), tool("银帆", "Go"), session="second")
    check_unknown(ask(path, "星河-01项目", at(2), session="second"))
    check_answer(ask(path, "银帆", at(2), session="second"), "Go", "X2", {"X2": version})


@pytest.mark.parametrize(("text", "qualifier", "needs_confirmation"), [
    ("银帆和北辰是两个项目。", {"polarity": "negated"}, False),
    ("我猜银帆可能就是北辰。", {"modality": "hypothesis"}, True),
    ("同事说银帆就是北辰。", {}, True),
])
def test_identity_requires_a_direct_affirmative_declaration(tmp_path, text, qualifier, needs_confirmation):
    path = tmp_path / "unconfirmed.db"
    write(path, "U1", text, at(1, 9), alias("银帆", "北辰", **qualifier), needs_confirmation=needs_confirmation)
    write(path, "U2", "北辰用 Go。", at(1, 10), tool("北辰", "Go"))
    check_unknown(ask(path, "银帆", at(2)))


@pytest.mark.parametrize(("text", "properties", "query_limits"), [
    ("北辰 6 月 10 日至 30 日用 Go。",
     {"time": TimeAnnotation(valid_from=date(2026, 6, 10), valid_to=date(2026, 6, 30))},
     {"valid_on": date(2026, 6, 1)}),
    ("北辰在外网部署时用 Go。", {"condition": deployment("外网")}, {"condition": deployment("内网")}),
], ids=["not-valid-on-date", "different-condition"])
def test_dispute_irrelevant_to_requested_fact_does_not_require_clarification(tmp_path, text, properties, query_limits):
    path = tmp_path / "inapplicable.db"
    write(path, "D1", "银帆就是北辰。", at(1, 9), alias("银帆", "北辰"))
    write(path, "D2", text, at(1, 10), tool("北辰", "Go").model_copy(update=properties))
    write(path, "D3", "银帆和北辰是两个项目。", at(2, 9), alias("银帆", "北辰", polarity="negated"))
    check_unknown(ask(path, "银帆", at(4), **query_limits))


def test_inapplicable_direct_fact_does_not_hide_a_relevant_dispute(tmp_path):
    path = tmp_path / "alternative.db"
    d1 = write(path, "D1", "银帆就是北辰。", at(1, 9), alias("银帆", "北辰"))
    write(path, "D2", "北辰在内网部署时用 Go。", at(1, 10), tool("北辰", "Go").model_copy(update={"condition": deployment("内网")}))
    d3 = write(path, "D3", "银帆和北辰是两个项目。", at(2, 9), alias("银帆", "北辰", polarity="negated"))
    write(path, "D4", "银帆在外网部署时用 Rust。", at(2, 10), tool("银帆", "Rust").model_copy(update={"condition": deployment("外网")}))
    conflict = ask(path, "银帆", at(4), condition=deployment("内网"))
    assert conflict.status == "needs_clarification" and conflict.answer_mode == "clarification"
    assert not conflict.evidence.records and "Go" not in conflict.text and "Rust" not in conflict.text
    assert set(conflict.source_citations) == {"D1", "D3"}
    assert set(conflict.version_citations) == {d1, d3}
