"""Semantic task contracts. Adapters return these objects; they do not write data."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from temporal_memory_next.memory.models import MemoryProposal, ComparisonResult
from temporal_memory_next.retrieval.contracts import QueryNeed, QueryBinding
from temporal_memory_next.retrieval.contracts import Coverage
from temporal_memory_next.memory.models import MemoryView
from temporal_memory_next.graph.contracts import EvidencePath
from datetime import datetime


class SemanticRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class MemoryProposalBatch(SemanticRecord):
    proposals: tuple[MemoryProposal, ...] = ()
    warnings: tuple[str, ...] = ()


class AnswerQualification(SemanticRecord):
    version_id: str
    status: str
    reason: str


class AnswerPathQualification(SemanticRecord):
    edge_ids: tuple[str, ...]
    status: str
    reason: str


class AnswerContext(SemanticRecord):
    """Approved facts and explicitly non-factual witnesses for explanation."""
    status: Literal["supported", "partial", "unknown", "conflicting", "unsupported", "needs_clarification"]
    facts: tuple[MemoryView, ...] = ()
    witnesses: tuple[MemoryView, ...] = ()
    paths: tuple[EvidencePath, ...] = ()
    path_qualifications: tuple[AnswerPathQualification, ...] = ()
    qualifications: tuple[AnswerQualification, ...] = ()
    gaps: tuple[str, ...] = ()
    coverage: Coverage
    known_as_of: datetime | None = None


class AnswerDraft(SemanticRecord):
    """The model proposes wording and version references, never truth status."""
    text: str = Field(min_length=1)
    version_citations: tuple[str, ...] = ()
