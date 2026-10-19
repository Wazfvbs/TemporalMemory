"""Additive temporal annotations; legacy facts and evaluation labels are untouched."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts.models import StrictRecord


class TemporalAnnotation(StrictRecord):
    version: Literal["temporal-annotation-v1"] = "temporal-annotation-v1"
    rule_version: Literal["source-time-v1"] = "source-time-v1"
    assertion_id: str
    assertion_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    episode_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_known_at: AwareDatetime
    created_at: AwareDatetime
    observed_at: AwareDatetime | None = None
    asserted_on: date | None = None
    asserted_start: date | None = None
    coverage_start: date | None = None
    coverage_through: date | None = None
    transition_on: date | None = None
    previous_object: str | None = None
    notes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def consistent(self):
        if self.created_at < self.evidence_known_at:
            raise ValueError("annotations cannot be backdated before their evidence")
        if self.observed_at is not None and self.observed_at > self.evidence_known_at:
            raise ValueError("observation cannot follow evidence knowledge time")
        if (self.coverage_start is None) != (self.coverage_through is None):
            raise ValueError("coverage requires both evidence bounds")
        if self.coverage_start is not None and self.coverage_start > self.coverage_through:
            raise ValueError("coverage is reversed")
        if (self.transition_on is None) != (self.previous_object is None):
            raise ValueError("a transition requires its previous state")
        return self


class TemporalRequest(StrictRecord):
    user_id: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    mode: Literal["latest_known", "strict_history"]
    known_as_of: AwareDatetime
    evaluated_at: AwareDatetime
    # Reanalysis is explicit: it does not recreate the old system's actual answer.
    interpretation: Literal["reanalysis", "recorded"]
    reference_at: AwareDatetime | None = None
    valid_on: date | None = None
    condition: str | None = None
    satisfied_conditions: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def query_shape(self):
        if self.evaluated_at < self.known_as_of:
            raise ValueError("knowledge cutoff cannot follow evaluation time")
        if self.mode == "latest_known":
            if self.reference_at is None or self.valid_on is not None:
                raise ValueError("latest_known requires reference_at and no valid_on")
        elif self.valid_on is None or self.reference_at is not None:
            raise ValueError("strict_history requires valid_on and no reference_at")
        if self.condition is not None and not self.condition.strip():
            raise ValueError("blank conditions are invalid")
        if any(not value.strip() for value in self.satisfied_conditions):
            raise ValueError("blank satisfied conditions are invalid")
        return self


class TemporalSupport(StrictRecord):
    kind: Literal["observation", "dated_assertion", "asserted_start", "coverage", "transition", "derived_coverage"]
    value: str
    polarity: Literal["affirmed", "negated"]
    from_day: date
    through_day: date
    assertion_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.from_day > self.through_day:
            raise ValueError("support dates are reversed")
        return self


class TemporalResolution(StrictRecord):
    version: Literal["temporal-resolution-v1"] = "temporal-resolution-v1"
    rule_version: Literal["temporal-resolver-v1"] = "temporal-resolver-v1"
    request: TemporalRequest
    status: Literal["supported", "unknown", "conflicting"]
    value: str | None = None
    supports: tuple[TemporalSupport, ...] = ()
    assertion_ids: tuple[str, ...] = ()
    episode_ids: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()

    @model_validator(mode="after")
    def answer_shape(self):
        if (self.status == "supported") != (self.value is not None):
            raise ValueError("only supported answers have a value")
        return self
