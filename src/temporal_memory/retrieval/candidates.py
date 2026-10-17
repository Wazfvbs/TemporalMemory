"""Candidate recall independent of model inference and update decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from temporal_memory.contracts import MemoryFact


class SemanticRetriever(Protocol):
    def retrieve_ids(
        self, query: MemoryFact, memories: Sequence[MemoryFact]
    ) -> Sequence[str]: ...


@dataclass(frozen=True)
class RetrievalResult:
    candidates: tuple[MemoryFact, ...]
    attribute_ids: tuple[str, ...]
    semantic_ids: tuple[str, ...]


class MockSemanticRetriever:
    """Explicit fixture IDs, without pretending to perform semantic inference."""

    def __init__(self, results: Mapping[str, Sequence[str]]) -> None:
        self._results = {key: tuple(value) for key, value in results.items()}

    def retrieve_ids(
        self, query: MemoryFact, memories: Sequence[MemoryFact]
    ) -> Sequence[str]:
        return self._results.get(query.fact_id, ())


class CandidateRetriever:
    """Union a complete subject/predicate scan with optional semantic recall.

    Semantic Top-K can add candidates but cannot remove exact attribute hits.
    The caller supplies the complete memory snapshot for this user.
    """

    def __init__(self, semantic: SemanticRetriever | None = None) -> None:
        self.semantic = semantic

    def retrieve(
        self, query: MemoryFact, memories: Sequence[MemoryFact]
    ) -> RetrievalResult:
        by_id = {fact.fact_id: fact for fact in memories}
        if len(by_id) != len(memories):
            raise ValueError("memory snapshot contains duplicate fact IDs")
        attribute_ids = tuple(sorted(
            fact.fact_id for fact in memories
            if fact.subject == query.subject and fact.predicate == query.predicate
        ))
        semantic_ids = tuple(sorted(set(
            self.semantic.retrieve_ids(query, memories) if self.semantic else ()
        )))
        unknown = set(semantic_ids) - by_id.keys()
        if unknown:
            raise ValueError("semantic retriever returned unknown fact IDs")
        ids = sorted(set(attribute_ids) | set(semantic_ids))
        return RetrievalResult(
            candidates=tuple(by_id[fact_id] for fact_id in ids),
            attribute_ids=attribute_ids,
            semantic_ids=semantic_ids,
        )
