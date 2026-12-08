"""Batch 3: retrieval completeness, version evidence and answer task failures."""

from datetime import datetime, date, timezone

import pytest
from pydantic import ValidationError

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.answer import compose_answer
from temporal_memory_next.application.contracts import EvidencePackage, QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import MemoryContent, MemoryView, SourceMessage
from temporal_memory_next.retrieval.contracts import Coverage
from temporal_memory_next.retrieval.ranking import StableObjectRanking
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.contracts import AnswerDraft, QueryNeed, MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter, RecordedResponseAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


def record(index=0, *, object_type="programming_language", **content_fields):
    return MemoryView(
        memory_id=f"m{index}", current_version_id=f"v{index}", version_ids=(f"v{index}",),
        source_ids=(f"s{index}",), recorded_at=NOW,
        content=MemoryContent(subject="我", relation="喜欢", object=f"语言-{index:03}",
                              object_type=object_type, **content_fields),
    )


def evidence(records=(), *, status=None, gaps=()):
    return EvidencePackage(records=records, status=status or ("supported" if records else "unknown"), gaps=gaps,
                           coverage=Coverage(visible_count=len(records), returned_count=len(records),
                                             matched_count=len(records), enumeration_complete=True))


@pytest.mark.parametrize("size", [0, 3, 51, 200])
def test_full_enumeration_is_not_bounded_recall(size):
    records = tuple(record(i) for i in range(size))
    retriever = MemoryRetriever(candidate_limit=10)
    need = QueryNeed(object_type="programming_language", wants_list=True)
    full = retriever.read_full_scope(need, records)
    bounded = retriever.find_for_query(need, records)
    assert len(full.candidates) == full.coverage.matched_count == size
    assert full.coverage.enumeration_complete and not full.coverage.truncated
    assert len(bounded.candidates) == min(size, 10)
    assert bounded.coverage.truncated == (size > 10)
    assert bounded.coverage.enumeration_complete == (size <= 10)


def test_known_wrong_type_does_not_reenter_when_exact_match_is_empty():
    results = MemoryRetriever().read_full_scope(QueryNeed(object_type="programming_language"),
                                               (record(object_type="fruit"),))
    assert results.candidates == ()
    assert results.coverage.matched_count == 0
    assert results.coverage.unresolved_type_count == 0


def test_unknown_type_is_reported_without_guessing_or_claiming_completeness():
    records = (record(0), record(1, object_type=None), record(2, object_type="fruit"))
    result = MemoryRetriever().read_full_scope(QueryNeed(object_type="programming_language"), records)
    assert result.candidates == (records[0],)
    assert result.coverage.visible_count == 3
    assert result.coverage.matched_count == 1
    assert result.coverage.unresolved_type_count == 1
    assert not result.coverage.enumeration_complete


def test_scope_filters_apply_before_unresolved_type_count():
    records = (record(0, object_type=None, context=(("project", "甲"),)),
               record(1, object_type=None, context=(("project", "乙"),)))
    result = MemoryRetriever().read_full_scope(QueryNeed(object_type="programming_language", context=(("project", "甲"),)), records)
    assert result.coverage.unresolved_type_count == 1


def test_untyped_question_can_recall_untyped_memory():
    records = (record(object_type=None),)
    result = MemoryRetriever().read_full_scope(QueryNeed(), records)
    assert result.candidates == records and result.coverage.enumeration_complete


def test_ranking_does_not_rewrite_coverage():
    candidates = MemoryRetriever(candidate_limit=1).find_for_query(QueryNeed(), (record(), record(1)))
    ranked = StableObjectRanking().rank(candidates)
    assert ranked.coverage == candidates.coverage


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_retrieval_limit_is_rejected_at_configuration(limit):
    with pytest.raises(ValueError, match="candidate_limit"):
        MemoryRetriever(candidate_limit=limit)


class DraftSemantic(MockSemanticAdapter):
    def __init__(self, draft=None, exception=None):
        self.draft, self.exception, self.calls = draft, exception, 0

    def answer(self, question, context):
        self.calls += 1
        if self.exception is not None:
            raise self.exception
        return self.draft


def test_valid_version_citations_are_mapped_to_display_memory_ids():
    draft = AnswerDraft(text="有证据的回答", version_citations=("v0", "v1"))
    adapter = DraftSemantic(draft)
    result = compose_answer("问题", evidence((record(), record(1))), adapter)
    assert result.answer_mode == "model" and result.answer_error is None
    assert result.answer_draft == draft
    assert result.version_citations == ("v0", "v1")
    assert result.memory_citations == ("m0", "m1")
    assert result.source_citations == ("s0", "s1")
    assert adapter.calls == 1


@pytest.mark.parametrize("cites,error", [
    (("v-foreign",), "citation_outside_evidence"),
    (("m0",), "citation_outside_evidence"),
    (("v0",), "incomplete_evidence_citations"),
    ((), "incomplete_evidence_citations"),
])
def test_invalid_or_incomplete_reference_never_becomes_final_answer(cites, error):
    draft = AnswerDraft(text="模型的未经认可的内容", version_citations=cites)
    result = compose_answer("问题", evidence((record(), record(1))), DraftSemantic(draft))
    assert result.answer_mode == "fallback" and result.answer_error == error
    assert result.answer_draft == draft  # do not rewrite the original proposal
    assert result.version_citations == ("v0", "v1")
    assert "未经认可" not in result.text


@pytest.mark.parametrize("status", ["unknown", "partial", "conflicting", "unsupported"])
def test_model_status_is_rejected_by_contract_and_application_keeps_qualification(status):
    records = () if status in ("unknown", "unsupported") else (record(),)
    with pytest.raises(ValidationError, match="status"):
        AnswerDraft(text="肯定答案", version_citations=(), status="supported")
    draft = AnswerDraft(text="依据给定资格说明结果", version_citations=tuple(r.current_version_id for r in records))
    result = compose_answer("问题", evidence(records, status=status), DraftSemantic(draft))
    assert result.status == status
    assert result.answer_error is None
    assert result.answer_mode == "model"


@pytest.mark.parametrize("error,code", [
    (TimeoutError(), "answer_timeout"),
    (ValueError("bad format"), "answer_failed"),
    (RuntimeError("program error"), "answer_failed"),
])
def test_answer_errors_keep_evidence_and_are_not_semantic_unknown(error, code):
    adapter, events = DraftSemantic(exception=error), []
    package = evidence((record(),))
    result = compose_answer("问题", package, adapter,
                            on_stage=lambda *event, **details: events.append((event, details)))
    assert result.evidence == package and result.status == "supported"
    assert result.answer_error == code and result.answer_mode == "fallback"
    assert adapter.calls == 1
    assert [event[:2] for event, _ in events] == [
        ("answer", "started"), ("answer", "failed"),
        ("answer_fallback", "started"), ("answer_fallback", "completed"),
    ]
    assert events[0][1]["step_id"] == events[1][1]["step_id"]
    assert events[2][1]["step_id"] == events[3][1]["step_id"]
    assert type(error).__name__ in events[1][1]["error"].message
    assert events[-1][0][2] == ("v0",)


@pytest.mark.parametrize("bad", [None, {}, "not structured"])
def test_invalid_adapter_result_is_an_explicit_contract_failure(bad):
    result = compose_answer("问题", evidence(), DraftSemantic(bad))
    assert result.answer_error == "answer_invalid_contract"
    assert result.version_citations == result.memory_citations == result.source_citations == ()


def test_failure_does_not_invent_references_when_evidence_is_empty():
    result = compose_answer("问题", evidence(), DraftSemantic(exception=TimeoutError()))
    assert result.status == "unknown"
    assert result.version_citations == result.memory_citations == result.source_citations == ()
    assert "证据不足" in result.text


def test_fallback_keeps_condition_modality_polarity_and_context():
    item = record(modality="plan", polarity="negated", condition="获批后",
                  context=(("project", "星河-01"),), time=TimeAnnotation(valid_from=date(2026, 1, 1)))
    result = compose_answer("问题", evidence((item,), status="partial"), DraftSemantic(exception=TimeoutError()))
    for expected in ("计划", "否定", "获批后", "星河-01", "2026-01-01", "未知", "部分结果"):
        assert expected in result.text


def test_two_versions_of_one_memory_require_two_version_references():
    first, second = record(), record(1).model_copy(update={"memory_id": "m0"})
    result = compose_answer("问题", evidence((first, second), status="conflicting"),
                            DraftSemantic(AnswerDraft(text="冲突", version_citations=("v0", "v1"))))
    assert result.memory_citations == ("m0",) and result.version_citations == ("v0", "v1")
    assert result.source_citations == ("s0", "s1")
    assert result.answer_mode == "model"
    from temporal_memory_next.evaluation.scorer import score

    summary = score("two-versions-one-memory", result)
    assert summary.version_citation_count == 2
    assert summary.memory_citation_count == 1
    assert summary.source_citation_count == 2
    assert summary.status == "conflicting"  # counts are not correctness scores


def test_old_recorded_response_is_retained_and_not_silently_relabelled():
    raw = {"text": "归档回答", "citations": ("m0",), "status": "supported"}
    adapter = RecordedResponseAdapter({"问题": raw})
    result = compose_answer("问题", evidence((record(),)), adapter)
    assert result.answer_error == "answer_invalid_output"
    assert result.answer_draft is None and result.answer_mode == "fallback"
    assert raw["citations"] == ("m0",)


def add(store, sid, value, *, kind=None, time=None, subject="我", relation="喜欢", known=NOW, retriever=None):
    source = SourceMessage(source_id=sid, session_id="s", text=f"{subject}{relation}{value}", message_at=known, known_at=known)
    proposal = MockSemanticAdapter._proposal(source, 0, relation, value, "fact")
    proposal = proposal.model_copy(update={"content": MemoryContent(subject=subject, relation=relation,
        object=value, object_type=kind, time=time or TimeAnnotation())})

    class FixedExtract(MockSemanticAdapter):
        def extract(self, source):
            return MemoryProposalBatch(proposals=(proposal,))

    return WriteApplication(store=store, semantic=FixedExtract(), retriever=retriever, clock=lambda: NOW).remember(source)


class QuerySemantic(MockSemanticAdapter):
    def __init__(self, need):
        self.need, self.received = need, ()

    def interpret(self, question, *, reference_at):
        return self.need

    def answer(self, question, context):
        self.received = context.facts
        return super().answer(question, context)


def ask(store, semantic, retriever=None, cutoff=None):
    return QueryApplication(store=store, semantic=semantic, retriever=retriever).ask(
        QueryRequest(session_id="s", question="查询", reference_at=NOW, known_as_of=cutoff))


def test_large_list_end_to_end_is_not_silently_truncated(tmp_path):
    store = SQLiteStore(tmp_path / "list.sqlite3")
    seed_retriever = MemoryRetriever(write_limit=60)
    for i in range(60):
        result = add(store, f"s{i}", f"L{i:02}", kind="programming_language", retriever=seed_retriever)
        assert result.status == "completed" and len(result.commits) == 1
    semantic = QuerySemantic(QueryNeed(wants_list=True, object_type="programming_language"))
    result = ask(store, semantic, MemoryRetriever(candidate_limit=5))
    assert result.status == "supported"
    assert len(result.evidence.records) == len(result.version_citations) == len(semantic.received) == 60
    assert result.evidence.coverage.enumeration_complete
    assert result.evidence.usage.fact_count == 60


def test_truncated_nonlist_with_qualified_fact_stays_supported(tmp_path):
    store = SQLiteStore(tmp_path / "partial.sqlite3")
    for i, kind in enumerate(("programming_language", "programming_language", None, "fruit")):
        add(store, f"s{i}", f"value{i}", kind=kind)
    semantic = QuerySemantic(QueryNeed(object_type="programming_language"))
    result = ask(store, semantic, MemoryRetriever(candidate_limit=1))
    assert result.status == "supported" and result.evidence.coverage.truncated
    # Binding sees the bounded pool only: do not claim semantic counts or
    # unknown-type findings for records it has not inspected.
    assert result.evidence.gaps == ()
    assert not result.evidence.coverage.enumeration_complete
    assert result.evidence.coverage.matched_count is None
    assert result.evidence.coverage.unresolved_type_count == 0
    assert len(result.evidence.records) == 1
    assert result.answer_mode == "model"


def test_truncated_list_with_qualified_fact_retains_coverage_gap(tmp_path):
    class BoundedRetriever(MemoryRetriever):
        def recall(self, need, records):
            # The standard open retriever enumerates a list. Exercise a provider
            # that can return only the first page of its matches.
            return self.find_for_query(need, records)

    store = SQLiteStore(tmp_path / "bounded-list.sqlite3")
    add(store, "s1", "Python")
    add(store, "s2", "Rust")
    result = ask(store, QuerySemantic(QueryNeed(wants_list=True)), BoundedRetriever(candidate_limit=1))
    assert result.status == "partial" and len(result.evidence.records) == 1
    assert result.evidence.gaps == ("candidate_scope_truncated",)
    assert result.evidence.coverage.truncated and not result.evidence.coverage.enumeration_complete


def test_truncated_nonlist_without_a_qualified_fact_retains_coverage_gap(tmp_path):
    store = SQLiteStore(tmp_path / "unmatched.sqlite3")
    add(store, "s1", "Python", kind="programming_language")
    add(store, "s2", "Rust", kind="programming_language")
    result = ask(store, QuerySemantic(QueryNeed(object_type="fruit")), MemoryRetriever(candidate_limit=1))
    assert result.status == "unknown" and result.evidence.coverage.truncated
    assert result.evidence.records == result.evidence.witnesses == ()
    assert result.evidence.gaps == ("no_matching_memory", "candidate_scope_truncated")


def test_provenance_usage_counts_unique_sources_without_claiming_direct_support(tmp_path):
    store = SQLiteStore(tmp_path / "sources.sqlite3")
    add(store, "s1", "Python")
    add(store, "s2", "Python")
    result = ask(store, QuerySemantic(QueryNeed(wants_list=True)))
    assert result.evidence.usage.fact_count == 1
    assert result.evidence.usage.provenance_source_count == 2
    assert result.evidence.usage.source_char_count == sum(len(s.text) for s in result.evidence.provenance_sources)
    assert {s.source_id for s in result.evidence.provenance_sources} == {"s1", "s2"}


def test_graph_evidence_includes_intermediate_fact_and_accurate_coverage(tmp_path):
    store = SQLiteStore(tmp_path / "path.sqlite3")
    time = TimeAnnotation(valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31))
    add(store, "s1", "项目甲", relation="参与", time=time)
    add(store, "s2", "Go", subject="项目甲", relation="使用", time=time)
    semantic = QuerySemantic(QueryNeed(subject="我", object="Go", wants_association=True))
    result = ask(store, semantic)
    assert result.status == "supported"
    assert len(result.version_citations) == result.evidence.usage.fact_count == 2
    assert result.evidence.coverage.matched_count == result.evidence.coverage.returned_count == 2
    assert len(result.evidence.qualifications) == 2
    assert set(result.evidence.paths[0].version_ids) == set(result.version_citations)


def test_future_source_is_not_in_usage_or_answer_input(tmp_path):
    store = SQLiteStore(tmp_path / "cutoff.sqlite3")
    add(store, "s1", "Python", known=datetime(2026, 1, 1, tzinfo=timezone.utc))
    add(store, "future", "secret", known=NOW)
    semantic = QuerySemantic(QueryNeed(wants_list=True))
    result = ask(store, semantic, cutoff=datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert result.evidence.usage.fact_count == result.evidence.usage.provenance_source_count == 1
    assert "secret" not in result.model_dump_json()
    assert [r.content.object for r in semantic.received] == ["Python"]
