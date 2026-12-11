"""S/R/M/A boundary regression. All semantic decisions here are offline fixtures."""

import ast
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.memory.changes import propose_change
from temporal_memory_next.memory.models import (ComparisonResult, MemoryContent, MemoryProposal, MemoryView,
                                              MemoryChange, MemoryChangeSet, SourceMessage, SourceQuote)
from temporal_memory_next.retrieval.contracts import QueryNeed, QueryBinding, BoundPath
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation, TargetTime


NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


def content(**kwargs):
    return MemoryContent(**({"subject": "我", "relation": "使用", "object": "工具甲"} | kwargs))


def source(sid="s1", *, known=NOW):
    return SourceMessage(source_id=sid, session_id="s", text="这是离线构造的事实来源。",
                         message_at=known, known_at=known)


def proposal(c=None, *, intent=None, sid="s1", target=None):
    src = source(sid)
    return MemoryProposal(proposal_id=sid + ":p0", session_id="s", source_id=sid, raw_text=src.text,
                          content=c or content(), explicit_intent=intent, target_memory_id=target,
                          evidence=SourceQuote(source_id=sid, start=0, end=len(src.text), text=src.text))


def view(c=None, mid="m1"):
    return MemoryView(memory_id=mid, current_version_id="v" + mid, recorded_at=NOW, content=c or content(), source_ids=("s1",))


def seed(store, sid, c, *, known=NOW):
    src = source(sid, known=known)
    store.save_source(src)
    p = proposal(c, sid=sid)
    result = store.commit(MemoryChangeSet(source_id=sid, session_id="s", changes=(MemoryChange(
        kind="add", session_id="s", proposal=p, recorded_at=NOW, reason="constructed fixture",
    ),)))
    return result.version_ids[0]


class Transport:
    def __init__(self, response):
        self.response, self.requests = response, []

    def complete(self, **request):
        self.requests.append(request)
        return self.response


def extraction(**fields):
    return {"assertions": [{"content": {"subject": "我", "relation": "使用", "object": "工具甲", **fields},
                             "quote": source().text}]}


def test_model_shape_is_converted_once_and_metadata_stays_local():
    transport = Transport(extraction(context={"project": "真实项目"}, time=None))
    result = RemoteSemanticAdapter(transport).extract(source())
    c = result.proposals[0].content
    assert c.context == (("project", "真实项目"),)
    assert c.time == TimeAnnotation()
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert set(inputs) == {"text", "message_at"}
    assert result.proposals[0].source_id == "s1"


def test_target_month_does_not_become_fact_validity():
    src = source().model_copy(update={"text": "我计划2026年12月使用工具甲。"})
    response = extraction(modality="plan", target_time={"expression": "2026年12月"})
    response["assertions"][0]["quote"] = src.text
    adapter = RemoteSemanticAdapter(Transport(response))
    c = adapter.extract(src).proposals[0].content
    assert c.target_time.expression == "2026年12月"
    assert c.time.valid_from is c.time.valid_to is None


@pytest.mark.parametrize("shape", [["project", "甲"], [{"project": "甲"}], [["project", "甲"]]])
def test_new_model_contract_does_not_accumulate_legacy_shape_repairs(shape):
    with pytest.raises(ValidationError):
        RemoteSemanticAdapter(Transport(extraction(context=shape))).extract(source())


def test_model_query_context_and_modality_are_explicit():
    adapter = RemoteSemanticAdapter(Transport({"subject": "我", "modality": "plan", "context": {"project": "甲"}}))
    need = adapter.interpret("计划", reference_at=NOW)
    assert need.context == (("project", "甲"),) and need.modality == "plan"


def test_open_relation_and_entity_aliases_survive_candidate_recall():
    r = view(content(subject="研究者甲", relation="常驻", object="杭州"))
    retriever = MemoryRetriever()
    assert retriever.recall(QueryNeed(subject="甲研究者", relation="居住"), (r,)).candidates == (r,)
    p = proposal(content(subject="甲研究者", relation="住在", object="杭州"))
    assert retriever.find_for_write(p, (r,)).candidates == (r,)


@pytest.mark.parametrize("noise_count", [0, 50, 100, 1000])
@pytest.mark.parametrize("list_query", [False, True], ids=["single", "list"])
def test_named_scope_reaches_binding_ahead_of_unrelated_projects(noise_count, list_query):
    context = (("project", "星河-01"),)
    target = view(content(context=context), "z-target")
    noise = tuple(
        view(content(context=(("project", f"星河-{i + 2:02}"),)), f"a-noise-{i}")
        for i in range(noise_count)
    )
    need = QueryNeed(relation="使用", context=context, wants_list=list_query)
    result = MemoryRetriever().recall(need, (*noise, target))
    assert [item.memory_id for item in result.candidates] == ["z-target"]
    assert result.coverage.visible_count == noise_count + 1
    assert result.coverage.returned_count == 1
    assert result.coverage.enumeration_complete and not result.coverage.truncated


def test_scope_preserves_within_project_limits_and_open_write_comparisons():
    scope = (("project", "星河-01"),)
    first = view(content(context=(*scope, ("用途", "采集"))), "a")
    second = view(content(context=(*scope, ("purpose", "采集")), relation="采用"), "b")
    other = view(content(context=(("project", "星河-01项目"),)), "c")
    records = (other, second, first)
    retriever = MemoryRetriever(candidate_limit=1)
    need = QueryNeed(relation="使用", context=(*scope, ("usage", "采集")))
    bounded = retriever.recall(need, records)
    assert bounded.candidates == (first,)
    assert bounded.coverage.truncated and not bounded.coverage.enumeration_complete
    full = retriever.recall(need.model_copy(update={"wants_list": True}), records)
    assert full.candidates == (first, second)
    assert full.coverage.enumeration_complete
    write = retriever.find_for_write(proposal(first.content), records)
    assert set(row.memory_id for row in write.candidates) == {"a", "b", "c"}
    assert not write.coverage.truncated


@pytest.mark.parametrize("field,value,reason", [
    ("context", (("project", "乙"),), "target_scope_mismatch"),
    ("condition", "批准后", "target_scope_mismatch"),
    ("modality", "plan", "target_scope_mismatch"),
    ("polarity", "negated", "target_polarity_mismatch"),
    ("object_type", "fruit", "target_type_mismatch"),
])
def test_model_equivalence_cannot_erase_domain_constraints(field, value, reason):
    old = content(context=(("project", "甲"),), object_type="tool")
    p = proposal(old.model_copy(update={field: value}))
    decision = propose_change(p, (view(old),), ComparisonResult(relation="equivalent", target_memory_id="m1", same_identity=True), recorded_at=NOW)
    assert decision.change_set is None and decision.deferred.reason == reason


def test_foreign_target_cannot_become_revision():
    decision = propose_change(proposal(content(object="工具乙"), intent="correct"), (view(),),
                              ComparisonResult(relation="contradictory", target_memory_id="other"), recorded_at=NOW)
    assert decision.deferred.reason == "target_outside_candidates"


def test_ambiguous_revision_is_deferred_and_preserves_proposal():
    p = proposal(content(object="工具丙"), intent="correct")
    decision = propose_change(p, (view(), view(content(object="工具乙"), "m2")),
                              ComparisonResult(relation="contradictory", target_memory_id="m1"), recorded_at=NOW)
    assert decision.deferred.reason == "change_target_ambiguous"
    assert decision.deferred.proposal == p


def test_semantic_alias_revision_adopts_existing_identity():
    old = view(content(relation="使用"))
    p = proposal(content(relation="采用", object="工具乙"), intent="correct")
    decision = propose_change(p, (old,), ComparisonResult(relation="contradictory", target_memory_id="m1", same_identity=True), recorded_at=NOW)
    change = decision.change_set.changes[0]
    assert change.kind == "correction" and change.proposal.content.relation == "使用"
    assert p.content.relation == "采用"


def test_repeated_observation_adds_provenance_without_inventing_interval():
    old = view(content(time=TimeAnnotation(observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))))
    p = proposal(content(time=TimeAnnotation(observed_at=NOW)))
    decision = propose_change(p, (old,), ComparisonResult(), recorded_at=NOW)
    assert decision.change_set.changes[0].kind == "merge"
    assert old.content.time.valid_to is None


def test_equivalent_label_cannot_merge_distinct_validity():
    p = proposal(content(time=TimeAnnotation(valid_from=date(2026, 1, 1))))
    decision = propose_change(p, (view(),), ComparisonResult(relation="equivalent", target_memory_id="m1"), recorded_at=NOW)
    assert decision.deferred.reason == "equivalent_time_mismatch"


def test_uncertain_correction_retains_source_and_unadopted_proposal(tmp_path):
    class Semantic(MockSemanticAdapter):
        def extract(self, src):
            return MemoryProposalBatch(proposals=(proposal(intent="correct"),))

        def compare(self, *args):
            pytest.fail("empty candidates must not call a model")

    store = SQLiteStore(tmp_path / "m.sqlite3")
    result = WriteApplication(store=store, semantic=Semantic()).remember(source())
    assert store.source("s1") == source()
    assert not store.snapshot("s") and not result.commits
    assert result.deferred[0].reason == "explicit_change_target_missing"
    assert result.status == "needs_clarification"
    assert result.proposals[0] == result.deferred[0].proposal


class BoundSemantic(MockSemanticAdapter):
    def __init__(self, need, binding=None):
        self.need, self.binding = need, binding
        self.seen = ()

    def interpret(self, question, *, reference_at):
        return self.need

    def bind(self, question, need, candidates):
        self.seen = candidates
        return self.binding or QueryBinding(direct_version_ids=tuple(r.current_version_id for r in candidates))


def ask(store, semantic, *, cutoff=None):
    return QueryApplication(store=store, semantic=semantic).ask(QueryRequest(
        session_id="s", question="离线问题", reference_at=NOW, known_as_of=cutoff))


def test_bind_existing_fact_by_version_not_literal_relation(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    vid = seed(store, "s1", content(relation="居住在", object="杭州", time=TimeAnnotation(
        valid_from=date(2026, 1, 1), valid_to=date(2026, 3, 31))))
    semantic = BoundSemantic(QueryNeed(relation="居住", mode="strict_history", valid_on=date(2026, 2, 15)), QueryBinding(direct_version_ids=(vid,)))
    result = ask(store, semantic)
    assert result.status == "supported" and result.evidence.records[0].content.object == "杭州"
    assert result.query_need.relation == "居住"
    assert result.query_binding.direct_version_ids == (vid,)


def test_foreign_version_binding_fails_before_answer(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    seed(store, "s1", content())
    with pytest.raises(StageFailure, match="binding_outside_candidates") as failure:
        ask(store, BoundSemantic(QueryNeed(), QueryBinding(direct_version_ids=("foreign",))))
    assert failure.value.error.stage == "binding"
    assert isinstance(failure.value.__cause__, ValueError)


def test_interpreted_cutoff_applies_before_semantic_binding(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    seed(store, "s1", content(object="早期"), known=datetime(2026, 1, 1, tzinfo=timezone.utc))
    seed(store, "s2", content(object="未来"), known=datetime(2026, 8, 1, tzinfo=timezone.utc))
    semantic = BoundSemantic(QueryNeed(known_as_of=datetime(2026, 2, 1, tzinfo=timezone.utc)))
    result = ask(store, semantic)
    assert [r.content.object for r in semantic.seen] == ["早期"]
    assert "未来" not in result.model_dump_json()


def test_model_cannot_broaden_explicit_cutoff(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    seed(store, "s1", content(), known=datetime(2026, 8, 1, tzinfo=timezone.utc))
    result = ask(store, BoundSemantic(QueryNeed(known_as_of=datetime(2026, 12, 1, tzinfo=timezone.utc))),
                 cutoff=datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert result.evidence.records == ()
    assert result.evidence.known_as_of.month == 2


@pytest.mark.parametrize("cutoff", ["2026-01-01T00:00:00", "not-a-date"])
def test_invalid_interpreted_cutoff_is_not_silently_ignored(tmp_path, cutoff):
    with pytest.raises(ValueError):
        ask(SQLiteStore(tmp_path / "m.sqlite3"), BoundSemantic(QueryNeed(known_as_of=cutoff)))


@pytest.mark.parametrize("fields,need,status,reason", [
    ({"modality": "plan"}, QueryNeed(modality="fact"), "unknown", "modality_mismatch"),
    ({"condition": "批准后"}, QueryNeed(), "unknown", "condition_not_established"),
    ({}, QueryNeed(condition="批准后"), "unknown", "condition_unknown"),
    ({"polarity": "negated"}, QueryNeed(polarity="affirmed"), "unknown", "polarity_mismatch"),
    ({"modality": "plan", "condition": "批准后"}, QueryNeed(modality="plan"), "supported", "latest_known_assertion"),
    ({"condition": "批准后"}, QueryNeed(condition="批准后"), "unknown", "condition_unresolved"),
])
def test_query_applicability_is_not_just_time(tmp_path, fields, need, status, reason):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    seed(store, "s1", content(**fields))
    result = ask(store, BoundSemantic(need))
    assert result.status == status
    assert result.evidence.qualifications[0].reason == reason


def test_association_hint_does_not_force_graph_when_direct_evidence_suffices(tmp_path, monkeypatch):
    import temporal_memory_next.application.evidence as module
    store = SQLiteStore(tmp_path / "m.sqlite3")
    vid = seed(store, "s1", content())
    monkeypatch.setattr(module, "find_qualified_paths", lambda *a, **kw: pytest.fail("unneeded graph traversal"))
    result = ask(store, BoundSemantic(QueryNeed(wants_association=True), QueryBinding(direct_version_ids=(vid,))))
    assert result.status == "supported" and not result.evidence.paths


def test_path_expansion_works_without_original_boolean_hint(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    interval = TimeAnnotation(valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31))
    first = seed(store, "s1", content(relation="参与", object="项目甲", time=interval))
    second = seed(store, "s2", content(subject="项目甲", relation="使用", object="Go", object_type="programming_language", time=interval))
    binding = QueryBinding(paths=(BoundPath(start="我", target="Go", version_ids=(first, second)),))
    result = ask(store, BoundSemantic(QueryNeed(object_type="programming_language"), binding))
    assert result.status == "supported" and result.evidence.usage.fact_count == 2
    assert set(result.version_citations) == {first, second}


def test_context_projection_is_not_traversable_fact(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    vid = seed(store, "s1", content(context=(("project", "项目甲"),)))
    result = ask(store, BoundSemantic(QueryNeed(), QueryBinding(paths=(BoundPath(start="我", target="项目甲", version_ids=(vid,)),))))
    assert result.status == "unknown" and "path_not_connected" in result.evidence.gaps


def test_unknown_type_does_not_become_a_programming_language(tmp_path):
    store = SQLiteStore(tmp_path / "m.sqlite3")
    seed(store, "s1", content(object_type=None))
    result = ask(store, BoundSemantic(QueryNeed(wants_list=True, object_type="programming_language")))
    assert result.status == "unknown" and not result.evidence.coverage.enumeration_complete
    assert "object_type_unresolved" in result.evidence.gaps


def test_memory_module_no_longer_depends_on_semantic_or_retrieval_contracts():
    for path in Path("src/temporal_memory_next/memory").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith(("temporal_memory_next.semantic", "temporal_memory_next.retrieval"))


def test_write_revision_and_late_knowledge_use_shared_view(tmp_path):
    old = content(subject="项目甲", relation="截止日期", object="2026-09-10")
    new = content(subject="项目甲", relation="交付截止", object="2026-10-15")

    class RevisionSemantic(MockSemanticAdapter):
        def extract(self, src):
            p = proposal(old if src.source_id == "e1" else new,
                         intent=None if src.source_id == "e1" else "correct", sid=src.source_id)
            return MemoryProposalBatch(proposals=(p,))

        def compare(self, p, candidates):
            return ComparisonResult(relation="contradictory", same_identity=True,
                                    target_memory_id=candidates[0].memory_id)

    store = SQLiteStore(tmp_path / "m.sqlite3")
    writer = WriteApplication(store=store, semantic=RevisionSemantic())
    first = writer.remember(source("e1", known=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    second = writer.remember(source("e2", known=datetime(2026, 8, 1, tzinfo=timezone.utc)))
    assert first.changes[0].kind == "add" and second.changes[0].kind == "correction"
    assert second.proposals[0].content.relation == "交付截止"
    assert second.changes[0].proposal.content.relation == "截止日期"
    early = ask(store, BoundSemantic(QueryNeed(subject="项目甲")), cutoff=datetime(2026, 2, 1, tzinfo=timezone.utc))
    current = ask(store, BoundSemantic(QueryNeed(subject="项目甲")))
    assert early.evidence.records[0].content.object == "2026-09-10"
    assert current.evidence.records[0].content.object == "2026-10-15"
    assert current.evidence.records[0].content.time.valid_from is None
    assert len(store.versions(first.commits[0].memory_ids[0])) == 2


def test_state_change_keeps_unknown_historical_end(tmp_path):
    class StateSemantic(MockSemanticAdapter):
        def extract(self, src):
            return MemoryProposalBatch(proposals=(proposal(content(relation="居住", object="杭州" if src.source_id == "e1" else "上海"),
                sid=src.source_id, intent=None if src.source_id == "e1" else "change"),))

        def compare(self, p, candidates):
            return ComparisonResult(relation="contradictory", target_memory_id=candidates[0].memory_id)

    store = SQLiteStore(tmp_path / "m.sqlite3")
    writer = WriteApplication(store=store, semantic=StateSemantic())
    first = writer.remember(source("e1", known=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    writer.remember(source("e2", known=datetime(2026, 8, 1, tzinfo=timezone.utc)))
    assert ask(store, BoundSemantic(QueryNeed())).evidence.records[0].content.object == "上海"
    assert all(v.content.time.valid_to is None for v in store.versions(first.commits[0].memory_ids[0]))
    historical = ask(store, BoundSemantic(QueryNeed(mode="strict_history", valid_on=date(2026, 3, 1))))
    assert historical.status == "unknown" and len(historical.evidence.witnesses) == 2


def test_remote_binding_only_receives_supplied_candidates():
    from temporal_memory_next.semantic.remote import _bind_handle

    handle = _bind_handle("vm1", set())
    transport = Transport({"direct_version_ids": [handle], "paths": [], "gaps": []})
    result = RemoteSemanticAdapter(transport).bind("在哪里", QueryNeed(), (view(),))
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert set(inputs) == {"question", "need", "candidates"}
    assert [row["version_id"] for row in inputs["candidates"]] == [handle]
    assert handle.startswith("c_") and handle[2:].isalpha() and handle[2:].islower()
    assert result.direct_version_ids == ("vm1",)


def test_mixed_accepted_and_deferred_write_is_business_partial(tmp_path):
    class Mixed(MockSemanticAdapter):
        def extract(self, src):
            first = proposal(content(relation="喜欢", object="Python"))
            second = proposal(content(relation="截止日期", object="明天"), intent="correct").model_copy(update={"proposal_id": "s1:p1"})
            return MemoryProposalBatch(proposals=(first, second))

        def compare(self, *args):
            return ComparisonResult(relation="uncertain")

    store = SQLiteStore(tmp_path / "m.sqlite3")
    result = WriteApplication(store=store, semantic=Mixed()).remember(source())
    assert result.status == "partial" and len(result.commits) == len(result.deferred) == 1
    assert len(store.snapshot("s")) == 1
