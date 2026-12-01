"""Answer evidence retains the reason a fact under another project name is usable."""

from datetime import datetime, timezone

import pytest

from temporal_memory_next.application.answer import compose_answer
from temporal_memory_next.application.evidence import build_evidence, clarify_project_identity
from temporal_memory_next.memory.models import MemoryContent, MemoryView, SourceMessage
from temporal_memory_next.memory.project_aliases import AliasLookup, PROJECT_ALIAS
from temporal_memory_next.retrieval.contracts import CandidateSet, Coverage, QueryBinding, QueryNeed
from temporal_memory_next.semantic.contracts import AnswerDraft
from temporal_memory_next.temporal.models import QueryTimeScope


NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
QUESTION = "星河项目用什么工具？"


def record(key, subject, relation, obj, **attributes):
    return MemoryView(memory_id=key, current_version_id="v-" + key, recorded_at=NOW, source_ids=("s-" + key,),
                      content=MemoryContent(subject=subject, relation=relation, object=obj, **attributes))


LINK = record("same", "星河", PROJECT_ALIAS, "银帆")
DENIAL = record("different", "银帆", PROJECT_ALIAS, "星河", polarity="negated")
TOOL = record("tool", "我", "使用", "Go", context=(("project", "银帆"),))


def package(facts, *, accepted=None, disputes=()):
    originals = {
        "s-same": "星河也叫银帆。", "s-different": "星河与银帆是不同的项目。", "s-tool": "我在银帆用 Go。",
    }
    sources = tuple(SourceMessage(source_id=sid, session_id="session", message_at=NOW, known_at=NOW, text=text)
                    for sid, text in originals.items())
    evidence = build_evidence(need=QueryNeed(context=(("project", "星河"),)), visible=facts,
        candidates=CandidateSet(candidates=facts, coverage=Coverage(visible_count=len(facts), returned_count=len(facts))),
        binding=QueryBinding(), scope=QueryTimeScope(reference_at=NOW), sources=sources, project_name="星河",
        project_links=AliasLookup(accepted or {}, {}))
    return clarify_project_identity(evidence, disputes, sources)


class Answer:
    def __init__(self, citations):
        self.citations = citations
        self.contexts = []

    def answer(self, question, context):
        self.contexts.append(context)
        return AnswerDraft(text="星河使用 Go。", version_citations=self.citations)


@pytest.mark.parametrize("citations,mode", [(("v-tool", "v-same"), "model"), (("v-tool",), "fallback")])
def test_alias_proof_is_a_required_citation_and_never_a_tool_fact(citations, mode):
    evidence = package((TOOL,), accepted={"银帆": (LINK,)})
    model = Answer(citations)
    result = compose_answer(QUESTION, evidence, model)
    assert result.status == "supported" and result.answer_mode == mode
    assert evidence.records == model.contexts[0].facts == (TOOL,)
    assert evidence.witnesses == model.contexts[0].witnesses == (LINK,)
    assert evidence.qualifications[-1].reason == "project_alias_support"
    assert evidence.usage.fact_count == 1 and evidence.usage.provenance_source_count == 2
    assert result.version_citations == ("v-tool", "v-same")
    assert result.source_citations == ("s-tool", "s-same")
    if mode == "fallback":
        assert "银帆" in result.text and "星河" in result.text
        assert result.answer_error == "incomplete_evidence_citations"


def test_conflicting_identity_needs_both_sources_and_no_model_call():
    result_model = Answer(())
    evidence = package((), disputes=(LINK, DENIAL))
    result = compose_answer(QUESTION, evidence, result_model)
    assert result_model.contexts == []
    assert result.answer_mode == "clarification" and result.status == "needs_clarification"
    assert "星河" in result.text and "银帆" in result.text
    assert evidence.records == () and evidence.witnesses == (LINK, DENIAL)
    assert {q.reason for q in evidence.qualifications} == {"project_alias_conflict"}
    assert result.source_citations == ("s-same", "s-different")


def test_direct_project_subject_answers_without_unneeded_alias_witness():
    direct = record("tool", "星河", "使用", "Go")
    evidence = package((direct,), accepted={"银帆": (LINK,)}, disputes=(DENIAL,))
    assert evidence.status == "supported"
    assert evidence.records == (direct,) and evidence.witnesses == ()
    assert evidence.records[0].content.context == ()
