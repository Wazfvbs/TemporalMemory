"""Pure shared evidence-time rules. Never reads SQLite or invokes a model."""
from datetime import date, timedelta
import re
from typing import Literal

from temporal_memory.core.domain import Record, Text, TimeInfo, PossibleTimeRange


def date_expression(expression, reference):
    if expression is None:
        return None
    match = re.fullmatch(r"(\d{4})(?:-|年)(\d{1,2})(?:-|月)(\d{1,2})日?", expression.strip())
    if match:
        return date(*map(int, match.groups()))
    if expression.strip() in {"今天", "昨天", "前天"}:
        return reference.date() - timedelta(days={"今天": 0, "昨天": 1, "前天": 2}[expression.strip()])
    if expression.strip() in {"上周", "上周开始"}:
        return reference.date() - timedelta(days=reference.weekday() + 7)
    return None


def draft_time(draft, source):
    values = [draft.start_expression, draft.end_expression, draft.target_expression,
              draft.uncertain_time_expression, draft.observation_evidence]
    if any(value and value not in source.text for value in values):
        raise ValueError("time_expression_not_in_source")
    start = date_expression(draft.start_expression, source.message_at)
    end = date_expression(draft.end_expression, source.message_at)
    possible = []
    for role, expression, resolved in (("start", draft.start_expression, start), ("end", draft.end_expression, end),
                                        ("event", draft.uncertain_time_expression, None)):
        if expression and resolved is None:
            possible.append(PossibleTimeRange(role=role, expression=expression))
    # Target times of plans cannot be promoted to proven validity bounds.
    if draft.modality in {"plan", "hypothesis"}:
        if draft.start_expression or draft.end_expression:
            possible.extend(PossibleTimeRange(role="target", expression=e) for e in
                            (draft.start_expression, draft.end_expression) if e)
        start = end = None
    observed = source.message_at if draft.observation_evidence and draft.modality == "fact" else None
    return TimeInfo(observed_at=observed, valid_from=start, valid_to=end,
        target_expression=draft.target_expression,
        expressions=tuple(dict.fromkeys(v for v in values if v)), possible_ranges=tuple(possible))


class TimeQualification(Record):
    status: Literal["supported", "unknown", "outside"]
    basis: Text


def qualify(assertion, *, mode, reference_at, valid_on=None, satisfied_conditions=()):
    if mode not in {"latest_known", "strict_history"} or (mode == "strict_history") != (valid_on is not None):
        raise ValueError("invalid_temporal_request")
    if assertion.known_at > reference_at:
        return TimeQualification(status="outside", basis="not_yet_known")
    if assertion.modality in {"plan", "hypothesis"}:
        return TimeQualification(status="unknown", basis="not_a_factual_assertion")
    if assertion.polarity == "unknown" or set(assertion.uncertainty) & {"content", "entity", "condition", "modality"}:
        return TimeQualification(status="unknown", basis="uncertain_assertion")
    c = assertion.condition
    if c.status == "unknown" or (c.status == "conditional" and c.text not in satisfied_conditions):
        return TimeQualification(status="unknown", basis="condition_not_established")
    day, t = valid_on or reference_at.date(), assertion.time
    if (t.valid_from and day < t.valid_from) or (t.valid_to and day > t.valid_to):
        return TimeQualification(status="outside", basis="outside_explicit_bounds")
    if t.valid_from and t.valid_to:
        return TimeQualification(status="supported", basis="explicit_interval")
    if day in (t.valid_from, t.valid_to) or (t.observed_at and t.observed_at.date() == day):
        return TimeQualification(status="supported", basis="direct_point_evidence")
    if mode == "latest_known":
        return TimeQualification(status="supported", basis="known_statement_not_continuity_proof")
    return TimeQualification(status="unknown", basis="unknown_bounds_do_not_imply_continuity")


def latest_versions(snapshot):
    versions = {}
    for v in sorted(snapshot.versions, key=lambda v: v.revision):
        versions[v.memory_id] = v
    return tuple(versions.values())


class StateSelection(Record):
    status: Literal["supported", "unknown", "conflicting"]
    assertion_ids: tuple[Text, ...] = ()
    reasons: tuple[Text, ...] = ()


def select_state(snapshot, subject_id, relation_id, *, mode="latest_known", valid_on=None,
                 condition=None, satisfied_conditions=()):
    by_id = {a.assertion_id: a for a in snapshot.assertions}
    relation = next((r for r in snapshot.relations if r.relation_id == relation_id), None)
    eligible, context = [], []
    for version in latest_versions(snapshot):
        canonical = by_id[version.canonical_assertion_id]
        if canonical.subject_id != subject_id or canonical.relation_id != relation_id:
            continue
        for identity in version.assertion_ids:
            a = by_id[identity]
            # A correction revises the assertion, not its historic source bytes.
            if a.object != canonical.object or a.modality != canonical.modality or a.polarity != canonical.polarity:
                continue
            if a.condition.text != condition or a.condition.status == "unknown":
                continue
            context.append(a)
            if version.standing != "recorded":
                continue
            q = qualify(a, mode=mode, reference_at=snapshot.known_as_of, valid_on=valid_on,
                        satisfied_conditions=satisfied_conditions)
            if q.status == "supported":
                eligible.append(a)
    if not eligible:
        return StateSelection(status="unknown", assertion_ids=tuple(a.assertion_id for a in context),
                              reasons=("no_sufficient_evidence",))
    if relation and relation.cardinality == "single" and mode == "latest_known":
        def anchor(a):
            t = a.time
            if t.valid_from and t.valid_to and t.valid_from <= snapshot.known_as_of.date() <= t.valid_to:
                return snapshot.known_as_of.date()
            return t.observed_at.date() if t.observed_at else t.valid_from or t.valid_to
        # Undated competing claims are not ordered by message arrival.
        dated = [anchor(a) for a in eligible if anchor(a)]
        if dated:
            eligible = [a for a in eligible if anchor(a) is None or anchor(a) == max(dated)]
    positive = {a.object.model_dump_json() for a in eligible if a.polarity == "affirmed"}
    negative = {a.object.model_dump_json() for a in eligible if a.polarity == "negated"}
    conflict = bool(positive & negative) or bool(relation and relation.cardinality == "single" and len(positive) > 1)
    return StateSelection(status="conflicting" if conflict else "supported" if positive else "unknown",
        assertion_ids=tuple(a.assertion_id for a in eligible), reasons=("contradictory_evidence",) if conflict else ())
