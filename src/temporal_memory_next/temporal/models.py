"""Time records shared by memory, query and graph flows."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class TemporalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class TargetTime(TemporalRecord):
    """When an intended event is scheduled, not validity of its assertion."""
    expression: str
    earliest: date | None = None
    latest: date | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.earliest and self.latest and self.earliest > self.latest:
            raise ValueError("target_time_reversed")
        return self


class TimeClaim(TemporalRecord):
    """A proposed time value with its original precision and supporting text."""
    role: Literal["observed", "valid_from", "valid_to"]
    value: str = Field(min_length=1)
    precision: Literal["day", "instant", "month", "unknown"]
    basis: str = Field(min_length=1)
    role_basis: str | None = Field(default=None, min_length=1)


class TimeAnnotation(TemporalRecord):
    observed_at: datetime | None = None
    observed_on: date | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    expression: str | None = None
    uncertainty: Literal["none", "unknown_boundary", "uncertain_interval"] = "none"
    claims: tuple[TimeClaim, ...] = ()
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def ordered(self):
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("valid_time_reversed")
        return self


class QueryTimeNormalization(TemporalRecord):
    valid_on: date | None = None
    known_as_of: AwareDatetime | None = None
    clarification_gaps: tuple[str, ...] = ()


class QueryTimeScope(TemporalRecord):
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    reference_at: datetime
    valid_on: date | None = None
    known_as_of: datetime | None = None

    @model_validator(mode="after")
    def strict_requires_day(self):
        if self.mode == "strict_history" and self.valid_on is None:
            raise ValueError("strict_history_requires_valid_on")
        if self.reference_at.tzinfo is None:
            raise ValueError("reference_at_must_be_timezone_aware")
        if self.known_as_of and self.known_as_of.tzinfo is None:
            raise ValueError("known_as_of_must_be_timezone_aware")
        return self


class TimeQualification(TemporalRecord):
    status: Literal["supported", "unknown", "not_applicable", "conflicting"]
    reason: str
    source_ids: tuple[str, ...] = ()
