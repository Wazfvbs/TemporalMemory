"""Versioned assertion and diagnostic records; never implicit accepted facts."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts.models import MemoryFact, StrictRecord, ValidDateRange
from temporal_memory.contracts.inference import ExtractionEvidence, InferenceAttempt


CURRENT_CUE = re.compile(r"现在|目前|今天|至今|仍|当前|\b(?:now|today|currently|still)\b", re.I)
ONLY_ONCE = re.compile(r"(?:只|仅)[^。；\n]{0,16}(?:一|1)次|\bonly\b.{0,30}\bonce\b", re.I)
NEGATION = re.compile(r"并非|不是|没有|未曾|不只|不仅|\b(?:not|never)\b", re.I)


class CompatibilityAssessment(StrictRecord):
    fact_id: str
    same_assertion: bool | None
    can_coexist: bool | None
    evidence_text: str | None


class TransitionMention(StrictRecord):
    previous_object: str
    new_object: str
    change_expression: str
    evidence_text: str
    single_change_evidence: str | None
    scope_start_expression: str | None
    scope_end_expression: str | None


class AssertionRecord(StrictRecord):
    assertion_id: str
    episode_id: str
    user_id: str
    known_at: AwareDatetime
    memory: MemoryFact
    evidence: ExtractionEvidence
    content_status: Literal["explicit", "ambiguous"]
    model_uncertain: bool = False
    polarity: Literal["affirmed", "negated", "unknown"]
    condition_scope: Literal["unconditional", "conditional", "unknown"]
    uncertainty_dimensions: tuple[Literal["content", "time", "condition", "modality"], ...] = ()
    current_observation: bool = False
    observation_evidence: str | None = None
    transition: TransitionMention | None = None
    protocol_version: Literal["assertion-memory-v2"] = "assertion-memory-v2"

    @model_validator(mode="after")
    def source_and_scope(self):
        if self.memory.source_episode_id != self.episode_id or self.known_at < self.memory.recorded_at:
            raise ValueError("assertion source and knowledge time must match its evidence")
        if (self.condition_scope == "conditional") != (self.memory.condition is not None):
            raise ValueError("explicit condition requires conditional scope")
        if self.current_observation and not self.observation_evidence:
            raise ValueError("current observation needs a source fragment")
        return self


class ProcessingEvent(StrictRecord):
    event_id: str
    run_id: str
    episode_id: str
    user_id: str
    occurred_at: AwareDatetime
    phase: Literal["received", "extracted", "prepared", "applied", "failed"]
    error_code: str | None = None


class ModelAttemptRecord(StrictRecord):
    attempt_id: str
    run_id: str
    episode_id: str
    user_id: str
    written_at: AwareDatetime
    trace: InferenceAttempt
    response_text: str | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class DerivedInterval(ValidDateRange):
    derivation_id: str
    user_id: str
    subject: str
    predicate: str
    object: str
    known_at: AwareDatetime
    source_assertion_ids: tuple[str, ...] = Field(min_length=2)
    rule_version: Literal["single-transition-v1"] = "single-transition-v1"
    role: Literal["derived_from_assertions"] = "derived_from_assertions"

    @model_validator(mode="after")
    def bounded(self):
        if self.valid_from is None or self.valid_to is None:
            raise ValueError("derived intervals must be bounded by evidence")
        if len(set(self.source_assertion_ids)) != len(self.source_assertion_ids):
            raise ValueError("derivation sources must be unique")
        return self


class AssertionAnswer(StrictRecord):
    status: Literal["supported", "unknown", "conflicting"]
    value: str | None
    role: Literal["latest_self_report", "derived_history"]
    evidence_episode_ids: tuple[str, ...] = ()
    assertion_ids: tuple[str, ...] = ()
    derivations: tuple[DerivedInterval, ...] = ()
    gaps: tuple[str, ...] = ()

    @model_validator(mode="after")
    def shape(self):
        if (self.status == "supported") != (self.value is not None):
            raise ValueError("only a supported answer has a value")
        return self


def validate_assertion_grounding(record: AssertionRecord, source_text: str):
    """Recheck the trust boundary even for records bypassing model adapters."""
    if record.evidence.evidence_text not in source_text or record.memory.object not in record.evidence.evidence_text:
        raise ValueError("assertion lacks literal source grounding")
    for expression in (record.evidence.start_expression, record.evidence.end_expression):
        if expression is not None and expression not in source_text:
            raise ValueError("assertion time expression lacks source grounding")
    if record.current_observation:
        text = record.observation_evidence
        if not text or text not in source_text or record.memory.object not in text or not CURRENT_CUE.search(text):
            raise ValueError("observation lacks source grounding")
    mention = record.transition
    if mention is None:
        return
    if (mention.new_object != record.memory.object or mention.new_object == mention.previous_object
            or mention.evidence_text not in source_text
            or any(t not in mention.evidence_text for t in
                   (mention.previous_object, mention.new_object, mention.change_expression))):
        raise ValueError("transition lacks source grounding")
    for text in (mention.single_change_evidence, mention.scope_start_expression, mention.scope_end_expression):
        if text is not None and text not in mention.evidence_text:
            raise ValueError("transition scope lacks source grounding")
    if mention.single_change_evidence and (not ONLY_ONCE.search(mention.single_change_evidence)
                                          or NEGATION.search(mention.single_change_evidence)):
        raise ValueError("transition uniqueness is not supported")
