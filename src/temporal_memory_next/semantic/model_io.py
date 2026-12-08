"""Model-facing outputs and their single conversion to shared domain contracts."""

from typing import Literal

from pydantic import Field

from temporal_memory_next.memory.models import MemoryContent
from temporal_memory_next.memory.conditions import Conditional, StatedCondition, require_condition_basis
from temporal_memory_next.temporal.models import TimeClaim
from temporal_memory_next.temporal.normalize import (association_time_request, normalize_condition_period,
                                                     normalize_query_time, normalize_target_time, normalize_time)
from .contracts import QueryNeed, SemanticRecord


def _anchored_condition(condition, reference_at):
    if not isinstance(condition, Conditional) or condition.proposition is None:
        return condition
    proposition = condition.proposition
    period = normalize_condition_period(proposition.time_scope, reference_at)
    return condition.model_copy(update={"proposition": proposition.model_copy(update={"time_scope": period})})


class ModelTimeClaim(SemanticRecord):
    """Model-facing time proposal, not a persisted validity annotation."""
    role: Literal["observed", "valid_from", "valid_to"]
    value: str = Field(min_length=1)
    precision: Literal["day", "instant", "month", "unknown"]
    basis: str = Field(min_length=1)
    role_basis: str | None = Field(default=None, min_length=1)


class ModelTargetTime(SemanticRecord):
    expression: str = Field(min_length=1)
    earliest: str | None = None
    latest: str | None = None


class ModelContent(SemanticRecord):
    """Model-facing JSON shape; storage representations stay behind S."""
    subject: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    object: str = Field(min_length=1)
    object_type: str | None = None
    context: dict[str, str] = Field(default_factory=dict)
    condition: StatedCondition | None = None
    modality: Literal["fact", "preference", "plan", "hypothesis"] = "fact"
    polarity: Literal["affirmed", "negated", "unknown"] = "affirmed"
    time: tuple[ModelTimeClaim, ...] | None = None
    target_time: ModelTargetTime | None = None

    def to_content(self, *, quote, reference_at):
        time = normalize_time(tuple(TimeClaim(**claim.model_dump()) for claim in self.time or ()),
                              source_text=quote, reference_at=reference_at,
                              assertion_terms=(self.subject, self.object))
        target = (normalize_target_time(**self.target_time.model_dump(), source_text=quote,
                                        reference_at=reference_at) if self.target_time else None)
        return MemoryContent(**self.model_dump(exclude={"context", "time", "target_time", "condition"}),
                             condition=_anchored_condition(self.condition, reference_at),
                             context=tuple(sorted(self.context.items())),
                             time=time, target_time=target)


class ModelQuery(SemanticRecord):
    subject: str = "我"
    relation: str | None = None
    object: str | None = None
    object_type: str | None = None
    context: dict[str, str] = Field(default_factory=dict)
    modality: Literal["fact", "preference", "plan", "hypothesis"] | None = None
    polarity: Literal["affirmed", "negated", "unknown"] | None = None
    condition: StatedCondition | None = None
    as_stated: bool = False
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    valid_on: str | None = None
    known_as_of: str | None = None
    wants_list: bool = False
    wants_association: bool = False

    def to_need(self, *, reference_at, question):
        require_condition_basis(self.condition, question)
        mode, valid_on = association_time_request(self.mode, self.valid_on, question=question,
                                                 association=self.wants_association, reference_at=reference_at)
        normalized = normalize_query_time(mode=mode, valid_on=valid_on,
                                          known_as_of=self.known_as_of, reference_at=reference_at)
        return QueryNeed(**self.model_dump(exclude={"context", "mode", "valid_on", "known_as_of", "condition"}),
                         mode=mode,
                         condition=_anchored_condition(self.condition, reference_at),
                         context=tuple(sorted(self.context.items())), **normalized.model_dump())


class ExtractedAssertion(SemanticRecord):
    content: ModelContent
    quote: str = Field(min_length=1)
    explicit_intent: Literal["add", "correct", "change", "withdraw"] | None = None
    target_version_id: str | None = Field(default=None, min_length=1)


class ExtractionResponse(SemanticRecord):
    assertions: tuple[ExtractedAssertion, ...]
    warnings: tuple[str, ...] = ()
