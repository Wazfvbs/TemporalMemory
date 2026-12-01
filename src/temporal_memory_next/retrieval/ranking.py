"""Replaceable ranking policies for candidate sets."""

from __future__ import annotations

from .contracts import CandidateSet


class StableObjectRanking:
    """A deterministic policy useful for offline replay and low-cost tests."""

    def rank(self, candidates: CandidateSet) -> CandidateSet:
        ordered = tuple(sorted(candidates.candidates, key=lambda item: (item.content.object, item.memory_id)))
        return CandidateSet(
            candidates=ordered,
            scores=tuple((item.memory_id, 1.0) for item in ordered),
            coverage=candidates.coverage,
        )
