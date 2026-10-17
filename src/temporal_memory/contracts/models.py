"""Validated records shared by future extraction, storage, and graph adapters.

These are transport/domain contracts, not persistence models or update policy.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictRecord(BaseModel):
    """Reject unknown fields/coercion and keep validated records immutable."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    @field_validator("*")
    @classmethod
    def text_is_not_blank(cls, value):
        if isinstance(value, str) and not value.strip():
            raise ValueError("text fields cannot be blank")
        if isinstance(value, (tuple, frozenset)):
            if any(isinstance(item, str) and not item.strip() for item in value):
                raise ValueError("text identifiers cannot be blank")
        return value


class UpdateAction(StrEnum):
    ADD = "ADD"
    MERGE = "MERGE"
    SUPERSEDE = "SUPERSEDE"
    COEXIST = "COEXIST"
    CONFIRM = "CONFIRM"
    IGNORE = "IGNORE"


class Episode(StrictRecord):
    episode_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    source_text: str = Field(min_length=1)
    recorded_at: AwareDatetime
    created_at: AwareDatetime


class ValidDateRange(StrictRecord):
    """Known valid dates are inclusive; missing bounds mean unknown.

    Unknown end dates do not imply indefinite validity. Queries return None
    when available bounds cannot prove inclusion or exclusion.
    """

    valid_from: date | None = None
    valid_to: date | None = None

    @model_validator(mode="after")
    def dates_are_ordered(self) -> ValidDateRange:
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("valid_from must be on or before valid_to")
        return self

    def contains(self, day: date) -> bool | None:
        """True/False when established by known bounds, else indeterminate."""

        if self.valid_from is not None and day < self.valid_from:
            return False
        if self.valid_to is not None and day > self.valid_to:
            return False
        if self.valid_from is None or self.valid_to is None:
            return None
        return True

    def overlaps(self, other: ValidDateRange) -> bool | None:
        """Conservative overlap of two inclusive, possibly partial ranges."""

        if self.valid_to is not None and other.valid_from is not None:
            if self.valid_to < other.valid_from:
                return False
        if other.valid_to is not None and self.valid_from is not None:
            if other.valid_to < self.valid_from:
                return False
        if (
            self.valid_from is None
            or self.valid_to is None
            or other.valid_from is None
            or other.valid_to is None
        ):
            return None
        return True


class MemoryFact(ValidDateRange):
    fact_id: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    object: str = Field(min_length=1)
    modality: str = Field(min_length=1)
    condition: str | None = Field(default=None, min_length=1)
    recorded_at: AwareDatetime
    retired_at: AwareDatetime | None = None
    status: str = Field(min_length=1)
    source_episode_id: str = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    supersedes_fact_id: str | None = None

    @model_validator(mode="after")
    def history_is_consistent(self) -> MemoryFact:
        if self.retired_at is not None and self.retired_at < self.recorded_at:
            raise ValueError("retired_at must be on or after recorded_at")
        if self.supersedes_fact_id == self.fact_id:
            raise ValueError("a fact cannot supersede itself")
        return self


class TemporalEdge(ValidDateRange):
    edge_id: str = Field(min_length=1)
    src_entity_id: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    dst_entity_id: str = Field(min_length=1)
    source_episode_id: str = Field(min_length=1)
    support_fact_ids: tuple[str, ...] = Field(min_length=1)


class Decision(StrictRecord):
    """Proposed action; it is not authorization to write to storage."""

    action: UpdateAction
    reason: str = Field(min_length=1)
    affected_fact_ids: tuple[str, ...] = ()


class UpdateEvent(Decision):
    update_id: str = Field(min_length=1)
    new_fact_id: str | None = None
    model_version: str | None = None
    created_at: AwareDatetime
    approved: bool
