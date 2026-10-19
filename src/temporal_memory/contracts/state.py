"""Persisted state decisions are distinct from six legacy storage actions."""

from __future__ import annotations

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts import PolicyConfig
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.contracts.temporal import TemporalResolution


class StateInput(StrictRecord):
    assertion_id: str
    assertion_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    annotation_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class StateDecision(StrictRecord):
    version: str = Field(default="state-decision-v1", pattern=r"^state-decision-v1$")
    decision_id: str = Field(min_length=1)
    recorded_at: AwareDatetime
    engine_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy_config: PolicyConfig
    evidence_budget: int = Field(default=3, ge=1)
    context_char_budget: int = Field(default=8000, ge=1)
    inputs: tuple[StateInput, ...]
    resolution: TemporalResolution

    @model_validator(mode="after")
    def consistent(self):
        if self.recorded_at < self.resolution.request.evaluated_at:
            raise ValueError("decision cannot precede its evaluation")
        ids = [item.assertion_id for item in self.inputs]
        if len(ids) != len(set(ids)):
            raise ValueError("state inputs must be unique")
        if not set(self.resolution.assertion_ids) <= set(ids):
            raise ValueError("answer evidence must belong to the frozen state inputs")
        return self
