"""HTTP boundary for the local workbench; domain contracts remain unchanged."""
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from temporal_memory.query.contracts import QuerySpec  # compatibility export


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




class QueryInput(Input):
    idempotency_key: str = Field(min_length=1, max_length=128)
    confirmed: Literal[True]
    query: QuerySpec
    # Auto uses the answer model for live natural-language queries only.
    # Old structured callers and explicit deterministic replays remain local.
    question: str | None = Field(default=None, max_length=2000)
    answer_mode: Literal["auto", "deterministic", "model"] = "auto"


class DraftInput(Input):
    question: str = Field(min_length=1, max_length=2000)
    known_as_of: AwareDatetime = Field(default_factory=now)

    @model_validator(mode="after")
    def cutoff(self):
        if self.known_as_of > now():
            raise ValueError("known_as_of cannot be in the future")
        return self


class QuestionInput(DraftInput):
    """One idempotent natural-language run, including parsing and answering."""
    idempotency_key: str = Field(min_length=1, max_length=128)
    valid_on: date | None = None
    satisfied_conditions: list[str] = Field(default_factory=list, max_length=30)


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
