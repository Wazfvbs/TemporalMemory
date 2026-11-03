"""Contracts for the natural-language query boundary.

The query plan is a proposal.  It never reads or writes the memory store by
itself; the local query engines remain the authority for evidence and time.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal, get_args
from copy import copy
from functools import lru_cache

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, create_model, model_validator
from pydantic_core import PydanticUndefined


@lru_cache
def complete_output(model, nonnull_fields=()):
    """Model responses must explicitly supply even null/empty fields.

    Local DTO defaults remain convenient for structured callers and old records.
    """
    fields = {}
    for name, field in model.model_fields.items():
        required = copy(field)
        required.default, required.default_factory = PydanticUndefined, None
        if name in nonnull_fields:
            required.annotation = next(t for t in get_args(field.annotation) if t is not type(None))
        fields[name] = (required.annotation, required)
    return create_model(model.__name__, __base__=model, **fields)


class QueryTerm(BaseModel):
    """A quoted phrase and its semantic meaning, independent of stored IDs."""
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    text: str = Field(min_length=1, description="Exact phrase copied from the question")
    meaning: str = Field(min_length=1, description="Short normalized semantic name, not a database ID")


class QueryPathLength(BaseModel):
    """An explicit path-length request, not the model's complexity estimate."""
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    text: str = Field(min_length=1, description="Exact path-length phrase from the question")
    hops: int = Field(ge=1, description="Number of edges explicitly requested by the user")


class QueryIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    operation: Literal["recall", "association"]
    subject: str | None = Field(default=None, description="Exact named subject phrase; null for the session user")
    relations: list[QueryTerm] = Field(default_factory=list, max_length=10)
    target: str | None = Field(default=None, description="Exact specific object phrase, never a requested category")
    category: QueryTerm | None = None
    context: str | None = Field(default=None, description="Exact purpose or topic phrase for semantic selection; not an entity or a condition")
    fact_time: str | None = Field(default=None, description="Exact phrase constraining fact validity; null if absent")
    knowledge_time: str | None = Field(default=None, description="Exact phrase limiting what was known; null if absent")
    condition: str | None = Field(default=None, description="Exact condition phrase; does not assert it is satisfied")
    modalities: list[Literal["current_fact", "historical_fact", "preference", "future_plan", "hypothesis"]] = Field(default_factory=list)
    clarification: str | None = None
    path_length: QueryPathLength | None = None

    @model_validator(mode="after")
    def path_is_an_association_constraint(self):
        if self.path_length is not None and self.operation != "association":
            raise ValueError("path_length requires an association query")
        return self


class QueryBinding(BaseModel):
    """Selection from visible vocabulary; cannot change intent or time scope."""
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    subject: str
    target: str | None = None
    predicates: list[str] = Field(default_factory=list, max_length=30)
    object_types: list[str] = Field(default_factory=list, max_length=10)
    clarification: str | None = None
    relevant_assertion_ids: list[str] | None = Field(default=None, max_length=30,
        description="Relevant candidate IDs; [] means no relevant memory, null only for local alias binding")


class QuerySpec(BaseModel):
    """Program-owned execution contract; never an LLM response schema."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["state", "graph", "recall"] = "state"
    subject: str = Field(default="user", min_length=1, max_length=200)
    predicate: str | None = None
    target: str | None = None
    predicates: list[str] = Field(default_factory=list, max_length=30)
    object_types: list[str] = Field(default_factory=list, max_length=10)
    modalities: list[str] = Field(default_factory=list, max_length=10)
    # Recall filters a stated condition, without treating it as fulfilled.
    condition_filter: str | None = None
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    known_as_of: AwareDatetime
    reference_at: AwareDatetime | None = None
    valid_on: date | None = None
    interpretation: Literal["reanalysis", "recorded"] = "reanalysis"
    condition: str | None = None
    satisfied_conditions: list[str] = Field(default_factory=list, max_length=30)
    max_hops: Literal[1, 2] = 2
    include_uncertain: bool = True
    fact_budget: int = Field(default=3, ge=1, le=3)
    assertion_budget: int = Field(default=3, ge=1, le=3)
    context_char_budget: int = Field(default=8000, ge=1, le=8000)

    @model_validator(mode="after")
    def shape(self):
        if self.known_as_of > datetime.now(timezone.utc):
            raise ValueError("known_as_of cannot be in the future")
        if self.mode == "strict_history":
            if self.valid_on is None or self.reference_at is not None:
                raise ValueError("strict_history requires valid_on and no reference_at")
        else:
            if self.valid_on is not None:
                raise ValueError("latest_known cannot contain valid_on")
            if self.reference_at is None:
                self.reference_at = self.known_as_of
        if self.kind == "state" and not self.predicate:
            raise ValueError("state requires predicate")
        if self.kind in {"graph", "recall"} and (self.predicate is not None or self.condition is not None):
            raise ValueError("graph uses predicates and satisfied_conditions")
        if self.kind != "recall" and (self.object_types or self.modalities or self.condition_filter is not None):
            raise ValueError("category and modality filters require recall")
        return self


class EvidenceBundle(BaseModel):
    """The only memory context that an answer model is allowed to read."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    protocol: Literal["evidence-bundle-v1"] = "evidence-bundle-v1"
    kind: Literal["state", "graph", "recall"]
    status: str
    known_as_of: AwareDatetime
    assertion_ids: tuple[str, ...] = ()
    episode_ids: tuple[str, ...] = ()
    evidence: tuple[dict[str, Any], ...] = ()
    paths: tuple[dict[str, Any], ...] = ()
    gaps: tuple[str, ...] = ()
    budget: dict[str, Any] = Field(default_factory=dict)
    incomplete: bool = False
    qualifications: tuple[dict[str, Any], ...] = ()
    engine_status: str | None = None
    temporal_qualification: str | None = None


class AnswerOutput(BaseModel):
    """Strict answer-model output; citations are checked locally afterwards."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    status: Literal["supported", "partial", "unknown", "conflicting", "insufficient_evidence", "unsupported"]
    text: str = Field(min_length=1, max_length=12000)
    citations: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
