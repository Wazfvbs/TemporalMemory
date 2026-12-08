"""Retrieval results describe candidates and coverage, never final truth."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from temporal_memory_next.memory.models import MemoryView
from temporal_memory_next.memory.conditions import StoredCondition


class RetrievalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class QueryNeed(RetrievalRecord):
    subject: str = "我"
    relation: str | None = None
    object: str | None = None
    object_type: str | None = None
    context: tuple[tuple[str, str], ...] = ()
    modality: Literal["fact", "preference", "plan", "hypothesis"] | None = None
    polarity: Literal["affirmed", "negated", "unknown"] | None = None
    condition: StoredCondition = None
    as_stated: bool = False
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    valid_on: date | None = None
    known_as_of: AwareDatetime | None = None
    clarification_gaps: tuple[str, ...] = ()
    wants_list: bool = False
    wants_association: bool = False


class BoundPath(RetrievalRecord):
    """Concrete existing endpoints and facts selected for a requested relation."""
    start: str
    target: str
    version_ids: tuple[str, ...] = Field(min_length=1)


class QueryBinding(RetrievalRecord):
    direct_version_ids: tuple[str, ...] = ()
    paths: tuple[BoundPath, ...] = ()
    gaps: tuple[str, ...] = ()


class Coverage(RetrievalRecord):
    matched_count: int | None = Field(default=None, ge=0, description="Bound candidates before applicability; unknown when recall is truncated")
    unresolved_type_count: int = Field(default=0, ge=0)
    enumeration_complete: bool = False
    visible_count: int
    returned_count: int
    truncated: bool = False
    reason: str = "full_scope"


class CandidateSet(RetrievalRecord):
    candidates: tuple[MemoryView, ...] = ()
    scores: tuple[tuple[str, float], ...] = ()
    coverage: Coverage
