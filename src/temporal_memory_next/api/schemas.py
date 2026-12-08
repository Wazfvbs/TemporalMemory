"""Transport schemas for the temporary rebuild API."""

from datetime import date, datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from temporal_memory_next.application.contracts import EvidenceBudget


def _iso_timestamp(value):
    """Decode HTTP date-time strings; keep every other field strictly typed."""
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def _iso_date(value):
    """Decode an HTTP calendar date without interpreting epochs or time points."""
    if not isinstance(value, str):
        return value
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date_must_use_yyyy_mm_dd")
    return parsed


Timestamp = Annotated[AwareDatetime, BeforeValidator(_iso_timestamp)]
CalendarDate = Annotated[date, BeforeValidator(_iso_date), Field(strict=True)]
Identifier = Annotated[str, Field(min_length=1, pattern=r"^[^/\\?#%\s]+$")]


class ApiRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, json_schema_serialization_defaults_required=True)


class SessionCreate(ApiRecord):
    session_id: Identifier | None = None


class MessageCreate(ApiRecord):
    text: str = Field(min_length=1)
    message_at: Timestamp | None = None
    known_at: Timestamp | None = None
    source_id: Identifier | None = None


class QueryCreate(ApiRecord):
    question: str = Field(min_length=1)
    reference_at: Timestamp | None = None
    known_as_of: Timestamp | None = None
    evidence_budget: EvidenceBudget | None = None
