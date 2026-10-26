"""Source-grounded domain records; no model, database, HTTP or UI dependency."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SourceMessage(Record):
    source_id: Text
    session_id: Text
    text: Text
    message_at: AwareDatetime
    known_at: AwareDatetime


class SourceQuote(Record):
    """Exact Unicode code-point offsets in the unchanged source (not UTF-16)."""
    source_id: Text
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: Text

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("quote end must follow start")
        return self


def validate_quote(quote: SourceQuote, source: SourceMessage) -> None:
    """Check source identity and verbatim text without normalization or repair."""
    if quote.source_id != source.source_id or source.text[quote.start:quote.end] != quote.text:
        raise ValueError("quote does not match its source")
    if quote.end > len(source.text):
        raise ValueError("quote exceeds source length")


class Entity(Record):
    entity_id: Text
    session_id: Text
    name: Text
    known_at: AwareDatetime
    # Open semantic type; None means unknown. Relations never assign this field.
    kind: Text | None = None
    aliases: tuple[Text, ...] = ()


class Relation(Record):
    relation_id: Text
    session_id: Text
    name: Text
    known_at: AwareDatetime
    surface_name: Text | None = None
    family: Text | None = None
    # New relations have no automatic exclusivity. A proposal cannot grant
    # itself authority to replace an existing state merely by naming a relation.
    cardinality: Literal["unknown", "single", "multiple"] = "unknown"


class EntityRef(Record):
    kind: Literal["entity"] = "entity"
    entity_id: Text


class LiteralValue(Record):
    kind: Literal["literal"] = "literal"
    value: Text
    datatype: Literal["text", "number", "date", "year", "unknown"] = "unknown"


ObjectValue = Annotated[EntityRef | LiteralValue, Field(discriminator="kind")]


class Condition(Record):
    status: Literal["unconditional", "conditional", "unknown"]
    text: Text | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.status == "conditional" and self.text is None:
            raise ValueError("conditional assertion requires its condition")
        if self.status == "unconditional" and self.text is not None:
            raise ValueError("unconditional assertion cannot contain a condition")
        return self


class PossibleTimeRange(Record):
    """Possibilities for a boundary, never a proven validity interval."""
    role: Literal["start", "end", "event", "target"]
    expression: Text
    earliest: date | None = None
    latest: date | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.earliest and self.latest and self.earliest > self.latest:
            raise ValueError("possible time range is reversed")
        return self


class TimeInfo(Record):
    observed_at: AwareDatetime | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    target_expression: Text | None = None
    expressions: tuple[Text, ...] = ()
    possible_ranges: tuple[PossibleTimeRange, ...] = ()

    @model_validator(mode="after")
    def ordered(self):
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("inclusive validity interval is reversed")
        return self


class Assertion(Record):
    assertion_id: Text
    session_id: Text
    subject_id: Text
    relation_id: Text
    object: ObjectValue
    modality: Literal["fact", "preference", "plan", "hypothesis"]
    polarity: Literal["affirmed", "negated", "unknown"]
    condition: Condition
    time: TimeInfo = Field(default_factory=TimeInfo)
    known_at: AwareDatetime
    evidence: SourceQuote
    uncertainty: tuple[Literal["content", "entity", "time", "modality", "condition"], ...] = ()
    # Qualifiers describe the assertion without turning every qualifier into
    # a new predicate (for example, likes + activity=eat).
    qualifiers: tuple[tuple[Text, Text], ...] = ()
    model_call_id: Text | None = None

    @model_validator(mode="after")
    def observation_is_not_future_knowledge(self):
        if self.time.observed_at and self.time.observed_at > self.known_at:
            raise ValueError("observation cannot follow assertion knowledge time")
        return self


class MemoryVersion(Record):
    """Append-only aggregation, not a source assertion or a dated truth claim.

    A different observation remains a different assertion. Aggregation does
    not extend validity or discard the source-specific conditions and dates.
    """
    version_id: Text
    memory_id: Text
    session_id: Text
    revision: int = Field(ge=1)
    previous_version_id: Text | None = None
    canonical_assertion_id: Text
    assertion_ids: tuple[Text, ...] = Field(min_length=1)
    standing: Literal["recorded", "needs_clarification", "withdrawn"]
    recorded_at: AwareDatetime
    reason: Text

    @model_validator(mode="after")
    def traceable(self):
        if len(set(self.assertion_ids)) != len(self.assertion_ids):
            raise ValueError("duplicate assertion references")
        if self.canonical_assertion_id not in self.assertion_ids:
            raise ValueError("canonical assertion must be a member")
        if (self.revision == 1) != (self.previous_version_id is None):
            raise ValueError("only the initial revision has no predecessor")
        if self.previous_version_id == self.version_id:
            raise ValueError("a version cannot precede itself")
        return self
