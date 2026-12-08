"""Protocols for replaceable semantic adapters."""

from __future__ import annotations

from datetime import datetime
from inspect import Parameter, signature
from typing import Protocol

from temporal_memory_next.memory.models import MemoryProposal, MemoryView, SourceMessage

from .contracts import AnswerContext, AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed, QueryBinding


def declares_keyword(method, name: str) -> bool:
    """Follow @wraps. A bare **kwargs forwarder may delegate to a legacy signature."""
    try:
        parameter = signature(method).parameters.get(name)
    except (TypeError, ValueError):
        return False
    return parameter is not None and parameter.kind in (Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY)


class SemanticAdapter(Protocol):
    def extract(self, source: SourceMessage) -> MemoryProposalBatch: ...

    def compare(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> ComparisonResult: ...

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed: ...

    def bind(self, question: str, need: QueryNeed, candidates: tuple[MemoryView, ...]) -> QueryBinding: ...

    def answer(self, question: str, context: AnswerContext) -> AnswerDraft: ...
