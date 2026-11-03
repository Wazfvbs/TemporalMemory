"""Shared read-only temporal resolver, initially exposed as an opt-in sidecar.

It never writes facts, retires versions, reads gold, or invokes a model. A later
integration can use its eligibility results in memory and graph entry points.
"""

from __future__ import annotations

from datetime import timezone

from temporal_memory.contracts.temporal import (
    TemporalAnnotation, TemporalRequest, TemporalResolution, TemporalSupport,
)
from temporal_memory.temporal.annotations import annotate
from temporal_memory.temporal.assertion_history import bounded_transitions


FACT_MODES = {"current_fact", "historical_fact"}


class TemporalResolver:
    def __init__(self, store, annotations, *, single_valued_predicates,
                 evidence_budget=3, context_char_budget=8000):
        if (type(evidence_budget) is not int or type(context_char_budget) is not int
                or min(evidence_budget, context_char_budget) < 1):
            raise ValueError("evidence budgets must be positive integers")
        self.store = store
        self.single_valued = frozenset(single_valued_predicates)
        self.budget, self.chars = evidence_budget, context_char_budget
        self.annotations = {}
        for raw in annotations:
            item = TemporalAnnotation.model_validate_json(raw.model_dump_json())
            if item.assertion_id in self.annotations:
                raise ValueError("duplicate temporal annotation")
            self.annotations[item.assertion_id] = item

    def _visible(self, query):
        # The SQL evidence cutoff comes before annotation construction or inference.
        visible = self.store.assertions(query.user_id, known_at=query.known_as_of)
        scoped = []
        for record in visible:
            fact = record.memory
            if (fact.subject, fact.predicate) != (query.subject, query.predicate):
                continue
            if (record.content_status != "explicit" or fact.modality not in FACT_MODES
                    or record.polarity not in {"affirmed", "negated"}
                    or set(record.uncertainty_dimensions) & {"content", "condition", "modality"}):
                continue
            if query.condition is None:
                if record.condition_scope != "unconditional":
                    continue
            elif (record.condition_scope != "conditional" or fact.condition != query.condition
                    or query.condition not in query.satisfied_conditions):
                continue
            item = self.annotations.get(record.assertion_id)
            if item is None or item.created_at > query.evaluated_at:
                continue
            if query.interpretation == "recorded" and item.created_at > query.known_as_of:
                continue
            expected = annotate(record, self.store.get_episode(record.episode_id), created_at=item.created_at)
            if item != expected:
                raise ValueError("temporal annotation is altered or bound to different evidence")
            scoped.append((record, item))
        return scoped

    @staticmethod
    def _supports(record, item):
        common = dict(value=record.memory.object, polarity=record.polarity,
                      assertion_ids=(record.assertion_id,))
        result = []
        for kind, day in (("observation", item.observed_at.date() if item.observed_at else None),
                          ("dated_assertion", item.asserted_on), ("asserted_start", item.asserted_start),
                          ("transition", item.transition_on)):
            if day is not None:
                result.append(TemporalSupport(kind=kind, from_day=day, through_day=day, **common))
        if item.coverage_start is not None:
            result.append(TemporalSupport(kind="coverage", from_day=item.coverage_start,
                                          through_day=item.coverage_through, **common))
        return result

    def _answer(self, query, status, records, supports=(), *, gaps=()):
        ids = tuple(sorted({sid for support in supports for sid in support.assertion_ids}))
        by_id = {record.assertion_id: record for record, _ in records}
        episodes = tuple(sorted({by_id[sid].episode_id for sid in ids}))
        if len(ids) > self.budget or sum(len(self.store.get_episode(s).source_text) for s in episodes) > self.chars:
            return TemporalResolution(request=query, status="unknown", gaps=("evidence_budget_exceeded",))
        values = {support.value for support in supports if support.polarity == "affirmed"}
        assumptions = []
        if query.mode == "latest_known" and status == "supported":
            assumptions.append("latest_known_is_defeasible_and_not_proof_of_current_validity")
        if any(s.kind == "derived_coverage" for s in supports):
            assumptions.append("single-transition-v1_requires_explicit_uniqueness_and_source_coverage")
        return TemporalResolution(request=query, status=status,
            value=next(iter(values)) if status == "supported" else None,
            supports=tuple(supports), assertion_ids=ids, episode_ids=episodes,
            assumptions=tuple(assumptions), gaps=tuple(gaps))

    def resolve(self, query: TemporalRequest) -> TemporalResolution:
        query = TemporalRequest.model_validate_json(query.model_dump_json())
        if query.predicate not in self.single_valued:
            raise ValueError("temporal state resolver requires a configured single-valued predicate")
        records = self._visible(query)
        supports = [s for record, item in records for s in self._supports(record, item)]
        if query.mode == "latest_known":
            return self._latest(query, records, supports)
        return self._history(query, records, supports)

    def _proofs(self, query, records, day):
        # A transient evidence projection, never a revised prediction or DB write.
        # The legacy proof builder uses bounds only as conflict witnesses; supply
        # verified coverage there, rather than treating legacy valid_to as truth.
        inputs = tuple(record.model_copy(update={"memory": record.memory.model_copy(update={
            "valid_from": item.coverage_start, "valid_to": item.coverage_through})})
            for record, item in records)
        conflicts = []
        proofs = bounded_transitions(inputs, single_valued_predicates=self.single_valued,
            conditions=query.satisfied_conditions, conflict_records=conflicts, conflict_day=day)
        supports = [TemporalSupport(kind="derived_coverage", value=p.object, polarity="affirmed",
            from_day=p.valid_from, through_day=p.valid_to, assertion_ids=p.source_assertion_ids) for p in proofs]
        return supports, {r.assertion_id for r in conflicts}

    def _latest(self, query, records, supports):
        # UTC transport clocks and local source clocks can coexist. Only the
        # reference calendar day matters here; explicit evidence dates remain
        # untouched. A midnight disagreement is a local semantic gap, not a
        # reason to fail the entire memory read or write transaction.
        days = {query.reference_at.astimezone(timezone(r.memory.recorded_at.utcoffset())).date()
                for r, _ in records}
        if len(days) > 1:
            return self._answer(query, "unknown", records,
                                gaps=("reference_calendar_day_ambiguous",))
        day = next(iter(days), query.reference_at.date())
        derived, conflicts = self._proofs(query, records, day)
        supports = supports + derived
        if conflicts:
            witnesses = [s for s in supports if conflicts.intersection(s.assertion_ids)]
            return self._answer(query, "conflicting", records, witnesses,
                                gaps=("conflicting_transition_constraints",))
        by_id = {r.assertion_id: a for r, a in records}
        applicable = []
        for support in supports:
            if support.from_day > day:
                continue
            if support.kind == "observation" and by_id[support.assertion_ids[0]].observed_at > query.reference_at:
                continue
            # An explicit coverage statement may cover the reference day itself.
            anchor = min(support.through_day, day)
            applicable.append((anchor, support))
        positive = [(d, s) for d, s in applicable if s.polarity == "affirmed"]
        if not positive:
            negatives = [s for _, s in applicable if s.polarity == "negated"]
            return self._answer(query, "unknown", records, negatives,
                                gaps=("no_positive_state_evidence",))
        latest = max(d for d, _ in positive)
        selected = [s for d, s in positive if d == latest]
        values = {s.value for s in selected}
        negatives = [s for d, s in applicable if s.polarity == "negated" and d >= latest and s.value in values]
        if len(values) > 1:
            return self._answer(query, "conflicting", records, selected + negatives,
                                gaps=("same_day_or_overlapping_state_conflict",))
        if negatives:
            same_day = any(d == latest and s in negatives for d, s in applicable)
            return self._answer(query, "conflicting" if same_day else "unknown", records,
                selected + negatives, gaps=("state_negated_without_replacement",))
        return self._answer(query, "supported", records, selected)

    def _history(self, query, records, supports):
        day = query.valid_on
        selected = [s for s in supports if s.from_day <= day <= s.through_day]
        derived, conflicts = self._proofs(query, records, day)
        selected.extend(s for s in derived if s.from_day <= day <= s.through_day)
        if conflicts:
            # Cite only actual conflict witnesses, never manufacture a supported value.
            witnesses = [s for s in supports if conflicts.intersection(s.assertion_ids)]
            return self._answer(query, "conflicting", records, witnesses,
                                gaps=("conflicting_transition_constraints",))
        values = {s.value for s in selected if s.polarity == "affirmed"}
        negatives = {s.value for s in selected if s.polarity == "negated"}
        if len(values) > 1 or values & negatives:
            return self._answer(query, "conflicting", records, selected,
                                gaps=("contradictory_temporal_evidence",))
        if values:
            return self._answer(query, "supported", records,
                                [s for s in selected if s.polarity == "affirmed"])
        # Known observations explain an information gap without claiming sufficiency.
        context = sorted(supports, key=lambda s: (s.through_day, s.assertion_ids), reverse=True)
        witnesses, ids = [], set()
        for support in context:
            proposed = ids | set(support.assertion_ids)
            if len(proposed) <= self.budget:
                witnesses.append(support)
                ids = proposed
        return self._answer(query, "unknown", records, witnesses,
            gaps=("no_evidence_covers_requested_day", "unknown_bounds_do_not_imply_continuity"))
