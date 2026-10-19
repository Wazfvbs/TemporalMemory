"""Bounded, source-linked conclusions over self-reported assertions.

No accepted fact or P4 edge is rewritten. A missing bound remains unknown.
The single-transition rule is narrower than general belief revision.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
from hashlib import sha256
import re

from temporal_memory.contracts.assertions import AssertionAnswer, DerivedInterval
from temporal_memory.temporal.dates import resolve_date_expression


FACT_MODALITIES = {"current_fact", "historical_fact"}
CHANGE_CUE = re.compile(r"搬|迁|变|调整|切换|更换|\b(?:move|change|switch)\b", re.I)
MONTH = re.compile(r"(?:(\d{4})年)?(\d{1,2})月")
APPROXIMATE = re.compile(r"大概|大约|可能|也许|记不清|左右|约在|约于|\b(?:about|perhaps|roughly)\b", re.I)


def explicit(record, conditions):
    return (record.content_status == "explicit" and record.polarity == "affirmed"
            and record.memory.modality in FACT_MODALITIES
            and not set(record.uncertainty_dimensions) & {"content", "condition", "modality"}
            and (record.condition_scope == "unconditional" or (
                record.condition_scope == "conditional" and record.memory.condition in conditions)))


def scope_start_latest(expression, record, anchor):
    """Latest possible onset for checking coverage, never fact validity.

    An omitted year needs a matching explicit year/month in the earlier anchor;
    it is not inferred merely from the system date.
    """
    parsed = resolve_date_expression(expression, recorded_at=record.memory.recorded_at)
    if parsed:
        return parsed.latest
    match = MONTH.fullmatch(expression)
    if not match:
        return None
    year, month = match.groups()
    if year is None:
        references = {(int(y), int(m)) for y, m in re.findall(r"(\d{4})年(\d{1,2})月", anchor.evidence.evidence_text)
                      if int(m) == int(month)}
        if len(references) != 1:
            return None
        year = next(iter(references))[0]
    try:
        return date(int(year), int(month), monthrange(int(year), int(month))[1])
    except ValueError:
        return None


def bounded_transitions(records, *, single_valued_predicates, conditions=frozenset(), conflict_records=None, conflict_day=None):
    """Pure deterministic proof builder; callers must prefilter by known_at."""
    conclusions = {}
    for transition in records:
        mention, fact = transition.transition, transition.memory
        if (not mention or fact.predicate not in single_valued_predicates or not explicit(transition, conditions)
                or not mention.single_change_evidence or not CHANGE_CUE.search(mention.single_change_evidence)
                or APPROXIMATE.search(mention.evidence_text)
                or not mention.scope_start_expression or not mention.scope_end_expression):
            continue
        change = resolve_date_expression(getattr(mention, "event_date_expression", mention.change_expression), recorded_at=fact.recorded_at)
        end = resolve_date_expression(mention.scope_end_expression, recorded_at=fact.recorded_at)
        if mention.scope_end_expression in {"现在", "至今", "目前", "当前", "now", "today"}:
            end_day = fact.recorded_at.date()
        else:
            end_day = end.earliest if end and end.earliest == end.latest else None
        if (not change or change.earliest != change.latest or end_day is None
                or change.latest > end_day or end_day > fact.recorded_at.date()):
            continue
        change_day = change.earliest
        for anchor in records:
            old = anchor.memory
            if (not explicit(anchor, conditions) or not anchor.current_observation
                    or anchor.known_at > transition.known_at
                    or (old.subject, old.predicate, old.condition) != (fact.subject, fact.predicate, fact.condition)
                    or old.object != mention.previous_object):
                continue
            anchor_day = old.recorded_at.date()
            start_latest = scope_start_latest(mention.scope_start_expression, transition, anchor)
            if start_latest is None or not start_latest <= anchor_day < change_day:
                continue
            conflicts = []
            for other in records:
                current = other.memory
                if ((current.subject, current.predicate) != (fact.subject, fact.predicate)
                        or not explicit(other, conditions)):
                    continue
                if other.current_observation and anchor_day <= current.recorded_at.date() <= end_day:
                    expected = mention.previous_object if current.recorded_at.date() < change_day else mention.new_object
                    if current.object != expected:
                        conflicts.append(other)
                if other.transition and other.assertion_id != transition.assertion_id:
                    extra = resolve_date_expression(getattr(other.transition, "event_date_expression", other.transition.change_expression), recorded_at=current.recorded_at)
                    if extra and extra.earliest <= end_day and extra.latest >= anchor_day:
                        if (extra.earliest != change_day or extra.latest != change_day
                                or other.transition.previous_object != mention.previous_object
                                or other.transition.new_object != mention.new_object):
                            conflicts.append(other)
                if current.valid_from is not None and current.valid_to is not None:
                    for lower, upper, expected in ((anchor_day, change_day - timedelta(days=1), mention.previous_object),
                                                    (change_day, end_day, mention.new_object)):
                        if current.valid_from <= upper and current.valid_to >= lower and current.object != expected:
                            conflicts.append(other)
            if conflicts:
                if conflict_records is not None and (conflict_day is None or anchor_day <= conflict_day <= end_day):
                    conflict_records.extend((anchor, transition, *conflicts))
                continue
            for lower, upper, value in ((anchor_day, change_day - timedelta(days=1), mention.previous_object),
                                        (change_day, end_day, mention.new_object)):
                sources = tuple(sorted((anchor.assertion_id, transition.assertion_id)))
                identity = repr((transition.user_id, fact.subject, fact.predicate, value, lower, upper, sources, "single-transition-v1"))
                result = DerivedInterval(derivation_id="derived_" + sha256(identity.encode()).hexdigest(),
                    user_id=transition.user_id, subject=fact.subject, predicate=fact.predicate,
                    object=value, valid_from=lower, valid_to=upper,
                    known_at=max(anchor.known_at, transition.known_at), source_assertion_ids=sources)
                conclusions[result.derivation_id] = result
    return tuple(conclusions[key] for key in sorted(conclusions))


class AssertionHistory:
    def __init__(self, store, *, single_valued_predicates, evidence_budget=3, context_char_budget=8000):
        if type(evidence_budget) is not int or type(context_char_budget) is not int or evidence_budget < 1 or context_char_budget < 1:
            raise ValueError("evidence budgets must be positive")
        self.store, self.single_valued = store, frozenset(single_valued_predicates)
        self.evidence_budget, self.context_char_budget = evidence_budget, context_char_budget

    def _records(self, user_id, subject, predicate, known_at):
        if (not all(isinstance(value, str) and value.strip() for value in (user_id, subject, predicate))
                or predicate not in self.single_valued or not isinstance(known_at, datetime)
                or known_at.tzinfo is None or known_at.utcoffset() is None):
            raise ValueError("invalid or unconfigured assertion history query")
        # SQL filtering occurs before any assertion is consumed by this module.
        return tuple(a for a in self.store.assertions(user_id, known_at=known_at)
                     if (a.memory.subject, a.memory.predicate) == (subject, predicate))

    def _answer(self, status, role, records=(), derivations=(), gaps=()):
        sources = tuple(sorted({a.episode_id for a in records}))
        ids = tuple(sorted({a.assertion_id for a in records}))
        chars = sum(len(self.store.get_episode(sid).source_text) for sid in sources)
        if len(ids) > self.evidence_budget or chars > self.context_char_budget:
            return AssertionAnswer(status="unknown", value=None, role=role, gaps=("evidence_budget_exceeded",))
        values = {d.object for d in derivations} if derivations else {a.memory.object for a in records}
        return AssertionAnswer(status=status, value=next(iter(values)) if status == "supported" else None,
            role=role, evidence_episode_ids=sources, assertion_ids=ids, derivations=tuple(derivations), gaps=gaps)

    def latest_observation(self, user_id, subject, predicate, *, known_at, satisfied_conditions=frozenset()):
        self._validate_conditions(satisfied_conditions)
        records = self._records(user_id, subject, predicate, known_at)
        observations = [a for a in records if explicit(a, satisfied_conditions) and a.current_observation]
        if not observations:
            return self._answer("unknown", "latest_self_report", gaps=("no_explicit_current_observation",))
        latest = max(a.memory.recorded_at for a in observations)
        selected = [a for a in observations if a.memory.recorded_at == latest]
        status = "supported" if len({a.memory.object for a in selected}) == 1 else "conflicting"
        return self._answer(status, "latest_self_report", selected,
                            gaps=("conflicting_current_self_reports",) if status == "conflicting" else ())

    def at(self, user_id, subject, predicate, day: date, *, known_at, satisfied_conditions=frozenset()):
        self._validate_conditions(satisfied_conditions)
        if type(day) is not date:
            raise ValueError("history query day must be a date")
        records = self._records(user_id, subject, predicate, known_at)
        conflicts = []
        proofs = bounded_transitions(records, single_valued_predicates=self.single_valued,
                                     conditions=satisfied_conditions, conflict_records=conflicts, conflict_day=day)
        selected = [proof for proof in proofs if proof.contains(day) is True]
        if selected:
            used = {sid for proof in selected for sid in proof.source_assertion_ids}
            status = "supported" if len({p.object for p in selected}) == 1 else "conflicting"
            return self._answer(status, "derived_history", [a for a in records if a.assertion_id in used], selected,
                                gaps=("conflicting_history_proofs",) if status == "conflicting" else ())
        if conflicts:
            unique = {a.assertion_id: a for a in conflicts}
            return self._answer("conflicting", "derived_history", tuple(unique.values()),
                                gaps=("conflicting_transition_evidence",))
        relevant = sorted((a for a in records if explicit(a, satisfied_conditions)), key=lambda a: a.known_at, reverse=True)
        return self._answer("unknown", "derived_history", relevant[:self.evidence_budget],
                            gaps=("no_valid_bounded_transition_proof", "history_boundaries_or_uniqueness_missing"))

    @staticmethod
    def _validate_conditions(conditions):
        if not isinstance(conditions, (set, frozenset)) or not all(isinstance(v, str) and v.strip() for v in conditions):
            raise ValueError("satisfied_conditions must be explicit condition strings in a set")

    def materialize(self, user_id, subject, predicate, *, known_at):
        records = self._records(user_id, subject, predicate, known_at)
        proofs = bounded_transitions(records, single_valued_predicates=self.single_valued)
        with self.store.transaction():
            for proof in proofs:
                self.store.add_derivation(proof, single_valued_predicates=self.single_valued)
        return proofs
