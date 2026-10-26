"""Assertion payload v3: original predictions and independently checked annotations.

The SQLite schema and accepted-fact contract remain unchanged. V2 payloads are
still parsed by their original model; V3 is an explicit runtime choice.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import AwareDatetime, JsonValue

from temporal_memory.contracts.assertions import (
    AssertionRecord, TransitionMention, ONLY_ONCE, NEGATION,
    validate_assertion_grounding,
)
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.temporal.dates import resolve_date_expression


class Resolution(StrictRecord):
    field: str
    original: str
    resolved: str
    rule: Literal["entity-id-v1", "unique-entity-format-v1", "source-whitespace-v1"]


class DatedTransition(TransitionMention):
    # Action words and the event date are distinct, source-grounded fields.
    event_date_expression: str
    constraint_evidence: str | None


class LayeredAssertionRecord(AssertionRecord):
    protocol_version: Literal["assertion-memory-v3"] = "assertion-memory-v3"
    transition: DatedTransition | None = None
    raw_memory: dict[str, JsonValue]
    validation_issues: tuple[str, ...] = ()
    resolutions: tuple[Resolution, ...] = ()
    observation_origin: Literal["model", "source-rule-v1", "none"] = "none"
    observation_time: AwareDatetime | None = None
    transition_origin: Literal["model", "source-rule-v1", "none"] = "none"


def parse_assertion(payload: str):
    version = json.loads(payload).get("protocol_version")
    model = LayeredAssertionRecord if version == "assertion-memory-v3" else AssertionRecord
    return model.model_validate_json(payload)


def validate_layered_grounding(record, source_text):
    if not isinstance(record, LayeredAssertionRecord):
        return validate_assertion_grounding(record, source_text)
    base = {k: v for k, v in record.model_dump().items() if k in AssertionRecord.model_fields}
    base.update(protocol_version="assertion-memory-v2", transition=None)
    validate_assertion_grounding(AssertionRecord.model_validate(base), source_text)
    if record.current_observation:
        if record.observation_time != record.memory.recorded_at or record.observation_origin == "none":
            raise ValueError("current observation needs a checked observation time and origin")
    elif record.observation_time is not None or record.observation_origin != "none":
        raise ValueError("inactive observation cannot have an observation time")
    mention = record.transition
    if mention is None:
        if record.transition_origin != "none":
            raise ValueError("inactive transition cannot have an origin")
        return
    if (record.transition_origin == "none" or mention.new_object != record.memory.object
            or mention.new_object == mention.previous_object
            or mention.evidence_text not in source_text
            or any(t not in mention.evidence_text for t in
                   (mention.previous_object, mention.new_object, mention.change_expression,
                    mention.event_date_expression))):
        raise ValueError("transition event lacks literal source grounding")
    parsed = resolve_date_expression(mention.event_date_expression, recorded_at=record.memory.recorded_at)
    if not parsed or parsed.earliest != parsed.latest or parsed.latest > record.memory.recorded_at.date():
        raise ValueError("transition date must be an exact observed event date")
    constraint = mention.constraint_evidence
    scope = (mention.single_change_evidence, mention.scope_start_expression, mention.scope_end_expression)
    if constraint is None:
        if any(v is not None for v in scope):
            raise ValueError("transition constraints need independent source evidence")
    elif (constraint not in source_text or any(t is not None and t not in constraint for t in scope)
          or not mention.single_change_evidence
          or not ONLY_ONCE.search(mention.single_change_evidence)
          or NEGATION.search(mention.single_change_evidence)):
        raise ValueError("transition constraint lacks literal uniqueness evidence")

