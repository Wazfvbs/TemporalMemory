"""Semantic task contracts and replaceable adapters."""

from .contracts import AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed
from .mock import MockSemanticAdapter, RecordedResponseAdapter

__all__ = [
    "AnswerDraft",
    "ComparisonResult",
    "MemoryProposalBatch",
    "MockSemanticAdapter",
    "QueryNeed",
    "RecordedResponseAdapter",
]
