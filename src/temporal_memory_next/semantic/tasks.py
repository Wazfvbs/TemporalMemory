"""Protocols for replaceable semantic adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from temporal_memory_next.memory.models import MemoryProposal, MemoryView, SourceMessage

from .contracts import AnswerContext, AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed, QueryBinding


class SemanticAdapter(Protocol):
    def extract(self, source: SourceMessage) -> MemoryProposalBatch: ...

    def compare(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> ComparisonResult: ...

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed: ...

    def bind(self, question: str, need: QueryNeed, candidates: tuple[MemoryView, ...]) -> QueryBinding: ...

    def answer(self, question: str, context: AnswerContext) -> AnswerDraft: ...
