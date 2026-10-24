"""Read-only state-graph-v1 projection and replay over frozen source inputs.

The legacy P4 projector, state resolver and database schemas are unchanged.
The private resolver visibility/support helpers are deliberately version-bound;
their bytes participate in the graph engine fingerprint.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import nullcontext
from datetime import timezone
from hashlib import sha256
from pathlib import Path

from temporal_memory.contracts.graph import GraphConfig, stable_id
from temporal_memory.contracts.state_graph import (
    GraphExclusion, GraphInput, GraphTransition, StateGraphEdge, StateGraphQuery, StateGraphSnapshot,
)
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.storage.state import StateStore, engine_hash
from temporal_memory.temporal.semantics import FACT_MODES, TemporalResolver


def graph_engine_hash():
    import temporal_memory.contracts.state_graph as contract
    import temporal_memory.memory.state as state
    import temporal_memory.reasoning.state_paths as paths
    return sha256(engine_hash().encode() + b"\n" + b"\n".join(
        Path(p).read_bytes() for p in (__file__, contract.__file__, state.__file__, paths.__file__))).hexdigest()


def _scope_key(record):
    fact = record.memory
    return fact.subject, fact.predicate, fact.condition


def _input_reason(item):
    record = item.record
    if record.memory.modality not in FACT_MODES:
        return "non_factual_modality"
    if record.polarity not in {"affirmed", "negated"}:
        return "unknown_polarity"
    if record.condition_scope == "unknown" or "condition" in record.uncertainty_dimensions:
        return "unknown_condition"
    if record.content_status != "explicit" or set(record.uncertainty_dimensions) & {"content", "modality"}:
        return "ambiguous_content_or_modality"
    if item.annotation is None:
        return "annotation_unavailable"
    return None


class StateGraphService:
    def __init__(self, store: StateStore, policy, config: GraphConfig | None = None):
        if not isinstance(store, StateStore):
            raise ValueError("state graph requires the state-v1 store")
        self.store, self.policy = store, policy
        self.config = GraphConfig.model_validate_json((config or GraphConfig()).model_dump_json())

    def project(self, query: StateGraphQuery) -> StateGraphSnapshot:
        query = StateGraphQuery.model_validate_json(query.model_dump_json())
        if query.evaluated_at > self.store.now():
            raise ValueError("evaluation time cannot be in the future")
        with self.store.read_snapshot():
            records = self.store.assertions(query.user_id, known_at=query.known_as_of)
            annotations = {a.assertion_id: a for a in self.store.annotations(query.user_id,
                evaluated_at=query.evaluated_at, known_as_of=query.known_as_of)
                if query.interpretation != "recorded" or a.created_at <= query.known_as_of}
            inputs = tuple(GraphInput(record=r, source=self.store.get_episode(r.episode_id),
                                      annotation=annotations.get(r.assertion_id))
                           for r in sorted(records, key=lambda r: r.assertion_id)
                           if not query.predicates or r.memory.predicate in query.predicates)
            return self._project(query, inputs)

    def _project(self, query, inputs):
        manager = StateMemoryManager(self.store, self.policy,
            evidence_budget=query.assertion_budget, context_char_budget=query.context_char_budget)
        groups, exclusions, edges, resolutions = defaultdict(list), [], [], []
        configured = self.policy.single_valued_predicates | self.policy.multi_valued_predicates
        for item in inputs:
            reason = _input_reason(item)
            if item.record.memory.predicate not in configured:
                reason = "unconfigured_predicate"
            if reason:
                exclusions.append(GraphExclusion(assertion_id=item.record.assertion_id, reason=reason))
            else:
                groups[_scope_key(item.record)].append(item)
        for (subject, predicate, condition), items in sorted(groups.items(), key=lambda g: repr(g[0])):
            condition_ok = condition is None or condition in query.satisfied_conditions
            if predicate in self.policy.single_valued_predicates and condition_ok:
                # The entire projection already holds one SQLite read snapshot;
                # reuse its evaluator without opening a nested transaction.
                resolution, _ = manager._evaluate(query.for_slot(subject, predicate, condition))
                resolutions.append(resolution)
                selected = self._single(query, items, resolution)
            else:
                selected = self._direct(query, items, condition_ok,
                                        single=predicate in self.policy.single_valued_predicates)
            edges.extend(selected)
            used = {aid for edge in selected for aid in edge.assertion_ids}
            for item in items:
                if item.record.assertion_id not in used:
                    reason = ("negative_assertion" if item.record.polarity == "negated" else
                              "not_selected_by_shared_state" if predicate in self.policy.single_valued_predicates
                              else "no_applicable_support")
                    exclusions.append(GraphExclusion(assertion_id=item.record.assertion_id, reason=reason))
        return StateGraphSnapshot(query=query, policy=manager.policy.config, config=self.config,
            engine_sha256=graph_engine_hash(), inputs=inputs,
            edges=tuple(sorted(edges, key=lambda e: e.edge_id)),
            resolutions=tuple(resolutions),
            transitions=tuple(GraphTransition(assertion_id=i.record.assertion_id,
                subject=i.record.memory.subject, predicate=i.record.memory.predicate,
                previous_object=i.annotation.previous_object, new_object=i.record.memory.object,
                observed_change_on=i.annotation.transition_on) for i in inputs
                if i.annotation is not None and i.annotation.transition_on is not None),
            exclusions=tuple(sorted(exclusions, key=lambda e: (e.assertion_id, e.reason))))

    def _edge(self, query, item, value, supports, ids, *, state, temporal, condition_ok,
              resolution=None, reasons=()):
        fact = item.record.memory
        derived = [s.kind == "derived_coverage" for s in supports]
        kind = "mixed" if any(derived) and not all(derived) else "derived" if any(derived) else "direct"
        return StateGraphEdge(edge_id=stable_id("state-edge", query.user_id, fact.subject,
                fact.predicate, value, fact.condition or ""), subject=fact.subject,
            predicate=fact.predicate, object=value, condition=fact.condition, kind=kind,
            state_status=state, temporal_status=temporal,
            condition_status="supported" if condition_ok else "unknown",
            assertion_ids=tuple(sorted(ids)), supports=tuple(supports), resolution=resolution,
            reasons=tuple(dict.fromkeys(reasons)))

    def _single(self, query, items, resolution):
        # A negative replacement or exhausted proof budget cannot resurrect an old state.
        if "state_negated_without_replacement" in resolution.gaps or "evidence_budget_exceeded" in resolution.gaps:
            return []
        if resolution.status == "supported":
            values = [resolution.value]
        elif resolution.status == "conflicting":
            values = sorted({s.value for s in resolution.supports if s.polarity == "affirmed"})
        else:
            values = sorted({i.record.memory.object for i in items if i.record.polarity == "affirmed"})
        result = []
        for value in values:
            supports = tuple(s for s in resolution.supports if s.value == value)
            ids = {aid for s in supports for aid in s.assertion_ids}
            if resolution.status == "supported":
                # All sources needed by the shared answer count, including a derived predecessor.
                ids.update(resolution.assertion_ids)
            elif resolution.status == "conflicting":
                # Opposing witnesses must not disappear from the path evidence budget.
                ids.update(resolution.assertion_ids)
            else:
                # An UNKNOWN explanation may cite a negative witness. Retain
                # the positive claim too; a negation is not an affirmative edge.
                ids.update(i.record.assertion_id for i in items
                           if i.record.memory.object == value and i.record.polarity == "affirmed"
                           and (query.mode != "latest_known" or not self._only_future_support(i, query)))
            if not ids:
                candidates = [i for i in items if i.record.memory.object == value and i.record.polarity == "affirmed"]
                if query.mode == "latest_known":
                    candidates = [i for i in candidates if not self._only_future_support(i, query)]
                ids = {i.record.assertion_id for i in candidates}
            if not ids:
                continue
            reasons = list(resolution.gaps + resolution.assumptions)
            temporal = resolution.status
            if query.mode == "latest_known":
                temporal = "conflicting" if resolution.status == "conflicting" else "unknown"
                reasons.append("latest_relation_is_not_proof_of_current_validity")
            result.append(self._edge(query, items[0], value, supports, ids, state=resolution.status,
                temporal=temporal, condition_ok=True, resolution=resolution, reasons=reasons))
        return result

    @staticmethod
    def _only_future_support(item, query):
        supports = TemporalResolver._supports(item.record, item.annotation)
        day = query.reference_at.astimezone(timezone(item.record.memory.recorded_at.utcoffset())).date()
        return bool(supports) and all(s.from_day > day or (s.kind == "observation" and
                    item.annotation.observed_at > query.reference_at) for s in supports)

    def _direct(self, query, items, condition_ok, *, single):
        # Multi-valued membership has no implicit recency-based replacement.
        offsets = {i.record.memory.recorded_at.utcoffset() for i in items}
        if len(offsets) > 1:
            raise ValueError("state-graph-v1 requires one source calendar offset per slot")
        day = (query.valid_on if query.mode == "strict_history" else
               query.reference_at.astimezone(timezone(next(iter(offsets)))).date())
        values = sorted({i.record.memory.object for i in items if i.record.polarity == "affirmed"})
        result = []
        for value in values:
            positive = [i for i in items if i.record.memory.object == value and i.record.polarity == "affirmed"]
            negative = [i for i in items if i.record.memory.object == value and i.record.polarity == "negated"]
            if query.mode == "latest_known":
                positive = [i for i in positive if not self._only_future_support(i, query)]
                negative = [i for i in negative if not self._only_future_support(i, query)]
            if not positive:
                continue
            pos_supports = [s for i in positive for s in TemporalResolver._supports(i.record, i.annotation)
                            if s.from_day <= day <= s.through_day]
            neg_supports = [s for i in negative for s in TemporalResolver._supports(i.record, i.annotation)
                            if s.from_day <= day <= s.through_day]
            temporal = "supported" if pos_supports else "unknown"
            reasons = []
            # Like the shared historical resolver, a negative needs support on
            # the requested date to defeat direct positive support on that date.
            # Latest association retains all negative claims for review instead.
            relevant_negative = negative if query.mode == "latest_known" else [
                i for i in negative if any(i.record.assertion_id in s.assertion_ids for s in neg_supports)]
            if relevant_negative:
                temporal = "conflicting" if pos_supports and neg_supports else "unknown"
                reasons.append("negative_evidence_requires_review")
            if query.mode == "latest_known":
                temporal = "unknown"
                reasons.append("latest_multivalue_membership_not_temporally_proven")
            if not pos_supports:
                reasons.append("no_evidence_covers_requested_day")
            if not condition_ok:
                reasons.append("condition_not_verified")
            # In strict history only the sufficient dated evidence needs returning.
            supports = pos_supports + neg_supports
            ids = ({aid for s in supports for aid in s.assertion_ids} if temporal == "supported" else
                   {i.record.assertion_id for i in positive + relevant_negative})
            result.append(self._edge(query, positive[0], value, supports, ids,
                state="unknown" if single else "not_applicable", temporal=temporal,
                condition_ok=condition_ok, reasons=reasons))
        return result

    def query(self, query):
        from temporal_memory.reasoning.state_paths import query_paths
        snapshot = self.project(query)
        return snapshot, query_paths(snapshot)


class _FrozenGraphStore(StateStore):
    """Minimal read-only StateStore view; no SQL connection or migration.

    This view exists only to invoke the unchanged primary state evaluator against
    the full frozen input set. It cannot append annotations or state decisions.
    """

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self._read_only = True

    def read_snapshot(self):
        return nullcontext()

    def now(self):
        return self.snapshot.query.evaluated_at

    def assertions(self, user_id, *, known_at):
        return tuple(i.record for i in self.snapshot.inputs
                     if i.record.user_id == user_id and i.record.known_at <= known_at)

    def annotations(self, user_id, *, evaluated_at, known_as_of=None):
        return tuple(i.annotation for i in self.snapshot.inputs if i.annotation
                     and i.record.user_id == user_id and i.annotation.created_at <= evaluated_at
                     and (known_as_of is None or i.record.known_at <= known_as_of))

    def get_episode(self, episode_id):
        return next(i.source for i in self.snapshot.inputs if i.source.episode_id == episode_id)

    def transaction(self):
        raise RuntimeError("frozen graph inputs are read-only")

    def close(self):
        pass


def validate_snapshot(snapshot):
    """Rebuild imported eligibility from frozen inputs, not claimed edge labels."""
    snapshot = StateGraphSnapshot.model_validate_json(snapshot.model_dump_json())
    if snapshot.engine_sha256 != graph_engine_hash():
        raise ValueError("graph rule fingerprint changed; use its archived implementation")
    expected = StateGraphService(_FrozenGraphStore(snapshot), snapshot.policy, snapshot.config).project(snapshot.query)
    if expected != snapshot:
        raise ValueError("graph eligibility or input provenance was altered")
    return snapshot
