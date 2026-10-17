"""Exact cosine Top-K for small corpora; no score-to-truth conversion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import fsum, sqrt

from temporal_memory.contracts import MemoryFact
from temporal_memory.contracts.inference import RankedMemory, RetrievalEvidence
from temporal_memory.providers.base import EmbeddingBackend, validated_vectors


BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


def fact_text(fact: MemoryFact) -> str:
    return f"{fact.subject} {fact.predicate} {fact.object}；类型：{fact.modality}；条件：{fact.condition or '未限定'}"


class DenseSemanticRetriever:
    def __init__(self, backend: EmbeddingBackend, *, top_k=5, query_instruction=BGE_QUERY_INSTRUCTION):
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        self.backend, self.top_k, self.query_instruction = backend, top_k, query_instruction

    def rank(self, query: str, documents: Mapping[str, str]) -> tuple[RankedMemory, ...]:
        if not documents:
            return ()
        ids = sorted(documents)
        texts = [(self.query_instruction or "") + query] + [documents[key] for key in ids]
        vectors = validated_vectors(self.backend.embed(texts), len(texts))
        normalized = []
        for vector in vectors:
            norm = sqrt(fsum(x * x for x in vector))
            normalized.append(tuple(x / norm for x in vector))
        query_vector = normalized[0]
        ranks = [RankedMemory(
            fact_id=key, score=max(-1.0, min(1.0, fsum(a * b for a, b in zip(query_vector, vector))))
        ) for key, vector in zip(ids, normalized[1:])]
        return tuple(sorted(ranks, key=lambda item: (-item.score, item.fact_id))[:self.top_k])

    def evidence(self, query: MemoryFact, memories: Sequence[MemoryFact]) -> RetrievalEvidence:
        if len({fact.fact_id for fact in memories}) != len(memories):
            raise ValueError("memory snapshot contains duplicate fact IDs")
        return RetrievalEvidence(
            model=self.backend.info, top_k=self.top_k, query_instruction=self.query_instruction or None,
            ranking=self.rank(fact_text(query), {fact.fact_id: fact_text(fact) for fact in memories}),
        )

    def retrieve_ids(self, query: MemoryFact, memories: Sequence[MemoryFact]) -> Sequence[str]:
        return tuple(item.fact_id for item in self.evidence(query, memories).ranking)
