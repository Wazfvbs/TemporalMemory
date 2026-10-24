"""HTTP boundary for the local workbench; domain contracts remain unchanged."""
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


def now():
    return datetime.now(timezone.utc)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionInput(Input):
    title: str = Field(default="新会话", min_length=1, max_length=200)
    mode: Literal["mock", "live"] = "mock"


class MessageInput(Input):
    idempotency_key: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=8000)
    recorded_at: AwareDatetime | None = None
    fixture_id: str | None = None

    @field_validator("text", "idempotency_key")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("blank input")
        return value  # Source bytes, including surrounding whitespace, are evidence.

    @model_validator(mode="after")
    def past(self):
        if self.recorded_at is not None and self.recorded_at > now():
            raise ValueError("recorded_at cannot be in the future")
        return self


class QuerySpec(Input):
    kind: Literal["state", "graph"] = "state"
    subject: str = Field(default="user", min_length=1, max_length=200)
    predicate: str | None = None
    target: str | None = None
    predicates: list[str] = Field(default_factory=list, max_length=30)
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
        if self.known_as_of > now():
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
        if self.kind == "graph" and (self.predicate is not None or self.condition is not None):
            raise ValueError("graph uses predicates and satisfied_conditions")
        return self


class QueryInput(Input):
    idempotency_key: str = Field(min_length=1, max_length=128)
    confirmed: Literal[True]
    query: QuerySpec


class DraftInput(Input):
    question: str = Field(min_length=1, max_length=2000)
    known_as_of: AwareDatetime = Field(default_factory=now)

    @model_validator(mode="after")
    def cutoff(self):
        if self.known_as_of > now():
            raise ValueError("known_as_of cannot be in the future")
        return self


class SessionView(BaseModel):
    id: str
    title: str
    mode: Literal["mock", "live"]
    created_at: str
    protocol: str


class SessionList(BaseModel):
    items: list[SessionView]


class RunAccepted(BaseModel):
    run_id: str
    created: bool
    status: Literal["queued", "running", "succeeded", "failed", "interrupted"]
    events_url: str
    result_url: str


class RunEvent(BaseModel):
    run_id: str
    seq: int
    occurred_at: str
    stage: str
    status: str
    artifact: dict
    protocol: str


class RunView(BaseModel):
    id: str
    session_id: str
    kind: Literal["message", "query"]
    key: str
    request: dict
    status: Literal["queued", "running", "succeeded", "failed", "interrupted"]
    created_at: str
    result: dict | None
    events: list[RunEvent]
