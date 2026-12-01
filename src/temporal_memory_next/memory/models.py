"""Domain records for the independent memory core."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from temporal_memory_next.temporal.models import TimeAnnotation, TargetTime


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class SourceQuote(Record):
    source_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("quote_end_must_follow_start")
        return self


class SourceMessage(Record):
    source_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    message_at: datetime
    known_at: datetime

    @model_validator(mode="after")
    def timezone_aware(self):
        if self.message_at.tzinfo is None or self.known_at.tzinfo is None:
            raise ValueError("source_times_must_be_timezone_aware")
        return self


class SourceSupport(Record):
    """A source that supports the adopted value. Older data may lack the span."""
    source_id: str = Field(min_length=1)
    quote: SourceQuote | None = None
    observation: datetime | date | None = None

    @model_validator(mode="after")
    def quote_belongs_to_source(self):
        if self.quote is not None and self.quote.source_id != self.source_id:
            raise ValueError("support_quote_source_mismatch")
        return self


class MemoryContent(Record):
    subject: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    object: str = Field(min_length=1)
    object_type: str | None = None
    context: tuple[tuple[str, str], ...] = ()
    condition: str | None = None
    modality: Literal["fact", "preference", "plan", "hypothesis"] = "fact"
    polarity: Literal["affirmed", "negated", "unknown"] = "affirmed"
    time: TimeAnnotation = Field(default_factory=TimeAnnotation)
    target_time: TargetTime | None = None

    @model_validator(mode="after")
    def context_keys(self):
        keys = [key for key, _ in self.context]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate_context_key")
        return self


class HistoricalTarget(Record):
    """Source wording identifying the old assertion and the extent of its correction."""
    old_value: str | None = Field(default=None, min_length=1)
    source_id: str | None = Field(default=None, min_length=1)
    scope: Literal["whole_segment", "partial", "unclear"]
    quote: str = Field(min_length=1)


class MemoryProposal(Record):
    proposal_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    content: MemoryContent
    source_id: str = Field(min_length=1)
    evidence: SourceQuote
    explicit_intent: Literal["add", "correct", "change", "withdraw"] | None = None
    target_memory_id: str | None = None
    historical_target: HistoricalTarget | None = None
    raw_text: str = Field(min_length=1)

    @model_validator(mode="after")
    def quote_matches(self):
        if self.evidence.source_id != self.source_id:
            raise ValueError("proposal_quote_source_mismatch")
        return self


class MemoryVersion(Record):
    version_id: str
    memory_id: str
    revision: int = Field(ge=1)
    content: MemoryContent
    kind: Literal["add", "merge", "correction", "state_change", "withdraw"]
    recorded_at: datetime
    source_ids: tuple[str, ...] = ()
    previous_version_id: str | None = None
    revises_version_id: str | None = None
    source_quote: SourceQuote | None = None
    source_observation: datetime | date | None = None


class MemoryView(Record):
    memory_id: str
    content: MemoryContent
    status: Literal["active", "withdrawn", "superseded"] = "active"
    source_ids: tuple[str, ...] = ()
    version_ids: tuple[str, ...] = ()
    current_version_id: str
    recorded_at: datetime
    direct_support: tuple[SourceSupport, ...] | None = None

    @property
    def supporting_source_ids(self) -> tuple[str, ...]:
        if self.direct_support is not None:
            return tuple(dict.fromkeys(entry.source_id for entry in self.direct_support))
        # A standalone pre-M3 view has no version history. Only a sole
        # source is unambiguous; historical lists remain available in source_ids.
        return self.source_ids if len(self.source_ids) == 1 else ()

    def already_supported_by(self, source_id: str, observation: datetime | date | None) -> bool:
        if observation is None:
            return source_id in self.supporting_source_ids
        if self.direct_support is None:
            return (source_id in self.supporting_source_ids
                    and observation == (self.content.time.observed_at or self.content.time.observed_on))
        return any(entry.source_id == source_id and entry.observation == observation for entry in self.direct_support)


class MemorySnapshot(Record):
    """Committed versions and their sources read from one database snapshot."""

    versions: tuple[MemoryVersion, ...] = ()
    sources: tuple[SourceMessage, ...] = ()


class MemoryChange(Record):
    kind: Literal["add", "merge", "correction", "state_change", "withdraw"]
    session_id: str
    proposal: MemoryProposal
    target_memory_id: str | None = None
    expected_version_id: str | None = None
    revises_version_id: str | None = None
    reason: str = Field(min_length=1)
    recorded_at: datetime


class MemoryChangeSet(Record):
    """One source and session, committed as one indivisible unit."""

    changes: tuple[MemoryChange, ...] = Field(min_length=1)
    source_id: str
    session_id: str

    @model_validator(mode="after")
    def consistent_scope(self):
        for change in self.changes:
            if (change.session_id != self.session_id
                    or change.proposal.session_id != self.session_id
                    or change.proposal.source_id != self.source_id):
                raise ValueError("change_set_scope_mismatch")
        return self


class CommitResult(Record):
    change_set: MemoryChangeSet
    memory_ids: tuple[str, ...]
    version_ids: tuple[str, ...]


class ComparisonResult(Record):
    """Semantic proposal consumed by M; it is not an approved operation."""
    relation: Literal["equivalent", "compatible", "contradictory", "uncertain", "new"] = "new"
    target_memory_id: str | None = None
    target_version_id: str | None = None
    same_identity: bool = False
    reason: str = "model_or_local_comparison"


class DeferredProposal(Record):
    proposal: MemoryProposal
    reason: str


class MemoryDecision(Record):
    change_set: MemoryChangeSet | None = None
    deferred: DeferredProposal | None = None
    already_supported_version_id: str | None = None


def context_value(content: MemoryContent, key: str) -> str | None:
    return dict(content.context).get(key)


def date_value(value: date | None) -> str | None:
    return value.isoformat() if value else None
