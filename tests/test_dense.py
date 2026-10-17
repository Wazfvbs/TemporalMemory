import pytest

from temporal_memory.providers import MockEmbeddingBackend, ModelCallError
from temporal_memory.retrieval.dense import BGE_QUERY_INSTRUCTION, DenseSemanticRetriever


def test_dense_ranking_normalizes_cosine_and_prefixes_only_query():
    backend = MockEmbeddingBackend({BGE_QUERY_INSTRUCTION + "query": [1.0, 0.0],
                                    "first": [1.0, 0.0], "large": [100.0, 100.0]})
    ranks = DenseSemanticRetriever(backend, top_k=1).rank("query", {"b": "large", "a": "first"})
    assert [item.fact_id for item in ranks] == ["a"]
    assert ranks[0].score == 1.0


@pytest.mark.parametrize("vector", [[], [0, 0], [float("nan"), 1], [float("inf"), 1], ["1", 0], [True, 0], [1, 0, 0]])
def test_invalid_vectors_cannot_enter_the_index(vector):
    backend = MockEmbeddingBackend({"query": [1, 0], "document": vector})
    with pytest.raises(ModelCallError, match="invalid_embedding_vectors"):
        DenseSemanticRetriever(backend, query_instruction=None).rank("query", {"id": "document"})


def test_dense_ties_are_stable_and_empty_corpus_does_not_call_model():
    backend = MockEmbeddingBackend({"query": [1, 0], "first": [1, 0], "second": [1, 0]})
    retriever = DenseSemanticRetriever(backend, query_instruction=None)
    assert retriever.rank("missing", {}) == ()
    assert [item.fact_id for item in retriever.rank("query", {"b": "second", "a": "first"})] == ["a", "b"]
