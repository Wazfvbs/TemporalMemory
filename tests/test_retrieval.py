import pytest

from temporal_memory.retrieval import CandidateRetriever, MockSemanticRetriever


def test_attribute_scan_survives_semantic_top_k_miss(fact_factory):
    query = fact_factory("new")
    conflict = fact_factory("conflict", object="世界模型")
    related = fact_factory("related", predicate="reading", object="世界模型论文")
    unrelated = fact_factory("other", subject="someone_else")
    retriever = CandidateRetriever(MockSemanticRetriever({"new": ["related"]}))
    result = retriever.retrieve(query, [unrelated, related, conflict])
    assert result.attribute_ids == ("conflict",)
    assert [fact.fact_id for fact in result.candidates] == ["conflict", "related"]


def test_mock_candidate_with_missing_source_id_is_rejected(fact_factory):
    retriever = CandidateRetriever(MockSemanticRetriever({"new": ["missing"]}))
    with pytest.raises(ValueError, match="unknown fact"):
        retriever.retrieve(fact_factory("new"), [fact_factory()])


def test_attribute_retrieval_is_deterministic(fact_factory):
    facts = [fact_factory("b"), fact_factory("a")]
    retriever = CandidateRetriever()
    assert retriever.retrieve(fact_factory("new"), facts) == retriever.retrieve(
        fact_factory("new"), list(reversed(facts))
    )
