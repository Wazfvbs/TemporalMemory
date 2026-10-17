"""Candidate memory retrieval and embedding adapters (Phases 2–3)."""

from temporal_memory.retrieval.candidates import (
    CandidateRetriever,
    MockSemanticRetriever,
    RetrievalResult,
    SemanticRetriever,
)
from temporal_memory.retrieval.dense import DenseSemanticRetriever

__all__ = [
    "CandidateRetriever", "MockSemanticRetriever", "RetrievalResult", "SemanticRetriever",
    "DenseSemanticRetriever",
]
