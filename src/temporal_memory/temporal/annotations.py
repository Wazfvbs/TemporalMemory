"""Source-bound temporal roles, independent of a model's legacy valid_to field.

This deliberately supports a small set of explicit Chinese date constructions.
Unsupported wording stays unannotated; it never becomes an interval by default.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import re

from temporal_memory.contracts.layered import validate_layered_grounding
from temporal_memory.contracts.temporal import TemporalAnnotation
from temporal_memory.temporal.dates import resolve_date_expression


DAY = r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日|今天|昨天|前天)"
TAIL = r"(?P<tail>[，,]?[^，,。；\n]*)"
RANGE = re.compile(rf"(?:从|自)(?P<start>{DAY})(?:起|开始)?(?:直到|到|至)(?P<end>{DAY}|现在|目前|至今)" + TAIL)
START = re.compile(rf"(?:从|自)(?P<day>{DAY})(?:起|开始)" + TAIL)
POINT = re.compile(rf"(?:在|于)(?P<day>{DAY})(?:当天)?" + TAIL)
APPROXIMATE = re.compile(r"大概|大约|左右|约在|约于|可能|也许|记不清|上旬|中旬|下旬")


def record_hash(record):
    return sha256(record.model_dump_json().encode("utf-8")).hexdigest()


def exact_day(expression, recorded_at):
    if expression in {"现在", "目前", "至今"}:
        return recorded_at.date()
    parsed = resolve_date_expression(expression, recorded_at=recorded_at)
    return parsed.earliest if parsed and parsed.earliest == parsed.latest else None


def annotate(record, episode, *, created_at: datetime) -> TemporalAnnotation:
    """Bind all interpretation to unmodified evidence and actual annotation time."""
    if (record.episode_id != episode.episode_id or record.user_id != episode.user_id
            or record.memory.recorded_at != episode.recorded_at
            or record.known_at < max(episode.created_at, episode.recorded_at)):
        raise ValueError("temporal annotation source mismatch")
    validate_layered_grounding(record, episode.source_text)
    quote, fact = record.evidence.evidence_text, record.memory
    values = {}
    notes = []
    if record.current_observation:
        values["observed_at"] = getattr(record, "observation_time", None) or fact.recorded_at
        notes.append("observation_is_not_onset_or_termination")
    # Each construction must bind the candidate object in the same source clause.
    precise = not APPROXIMATE.search(quote)
    ranges = [m for m in RANGE.finditer(quote) if fact.object in m.group("tail")] if precise else []
    if len(ranges) == 1:
        match = ranges[0]
        lower = exact_day(match.group("start"), fact.recorded_at)
        upper = exact_day(match.group("end"), fact.recorded_at)
        if lower is not None and upper is not None and lower <= upper:
            values.update(coverage_start=lower, coverage_through=upper)
            notes.append("coverage_end_is_not_fact_termination")
    starts = [m for m in START.finditer(quote) if fact.object in m.group("tail")] if precise else []
    if len(starts) == 1:
        values["asserted_start"] = exact_day(starts[0].group("day"), fact.recorded_at)
    points = [m for m in POINT.finditer(quote) if fact.object in m.group("tail")] if precise else []
    if len(points) == 1:
        values["asserted_on"] = exact_day(points[0].group("day"), fact.recorded_at)
    mention = record.transition
    if mention is not None and precise:
        expression = getattr(mention, "event_date_expression", mention.change_expression)
        day = exact_day(expression, fact.recorded_at)
        if day is not None and day <= fact.recorded_at.date():
            values.update(transition_on=day, previous_object=mention.previous_object)
            notes.append("transition_does_not_fill_unobserved_history")
    if fact.valid_to is not None:
        notes.append("legacy_valid_to_not_used_as_termination")
    return TemporalAnnotation(assertion_id=record.assertion_id,
        assertion_sha256=record_hash(record), episode_sha256=record_hash(episode),
        evidence_known_at=record.known_at, created_at=created_at, notes=tuple(notes), **values)
