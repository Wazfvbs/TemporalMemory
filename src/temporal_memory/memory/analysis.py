"""Replaceable semantic analysis protocol and explicit local fixtures."""

from collections.abc import Mapping, Sequence
from typing import Protocol

from temporal_memory.contracts import MemoryFact
from temporal_memory.memory.models import SemanticAnalysis


class SemanticAnalyzer(Protocol):
    def analyze(
        self, candidate: MemoryFact, memories: Sequence[MemoryFact]
    ) -> SemanticAnalysis: ...


class MockSemanticAnalyzer:
    def __init__(self, analyses: Mapping[str, SemanticAnalysis]) -> None:
        self._analyses = dict(analyses)

    def analyze(
        self, candidate: MemoryFact, memories: Sequence[MemoryFact]
    ) -> SemanticAnalysis:
        # Missing fixtures fail visibly; never manufacture a confident label.
        return self._analyses[candidate.fact_id]
