"""Main state API and versioned writer; old MemoryManager remains compatible."""

from __future__ import annotations

from datetime import timezone
from hashlib import sha256
from uuid import uuid4

from temporal_memory.contracts import Decision, IngestRequest, PolicyConfig, UpdateAction
from temporal_memory.contracts.state import StateDecision, StateInput
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.memory.retention import RetentionMemoryManager, RetentionPolicy
from temporal_memory.storage.state import StateStore, engine_hash
from temporal_memory.temporal.annotations import record_hash
from temporal_memory.temporal.semantics import TemporalResolver


class StatePolicy(RetentionPolicy):
    def decide(self, request, candidates):
        result = super().decide(request, candidates)
        fact = request.candidate
        if (result.action == UpdateAction.SUPERSEDE and fact.modality in {"current_fact", "historical_fact"}
                and fact.predicate in self.config.single_valued_predicates):
            return Decision(action=UpdateAction.CONFIRM, affected_fact_ids=result.affected_fact_ids,
                reason="状态选择由独立时间裁定记录；旧 SUPERSEDE 会补写历史结束日，保留断言和旧区间等待明确边界")
        return result


class StateMemoryManager(RetentionMemoryManager):
    def __init__(self, store, config, *, evidence_budget=3, context_char_budget=8000):
        if not isinstance(store, StateStore):
            raise ValueError("state manager requires StateStore")
        config = PolicyConfig.model_validate(config.model_dump() | {"version": "state-storage-v1"})
        super().__init__(store, config)
        self.policy = StatePolicy(config)
        self.evidence_budget, self.context_char_budget = evidence_budget, context_char_budget

    def accepted(self, *args, **kwargs):
        raise RuntimeError("state-v1 requires query_state/preview_state; store.list_latest is a legacy storage projection")

    def at(self, *args, **kwargs):
        raise RuntimeError("state-v1 requires an explicit strict_history request through query_state/preview_state")

    def _evaluate(self, request):
        request = TemporalRequest.model_validate_json(request.model_dump_json())
        if request.evaluated_at > self.store.now():
            raise ValueError("evaluation time cannot be in the future")
        records = tuple(r for r in self.store.assertions(request.user_id, known_at=request.known_as_of)
                        if (r.memory.subject, r.memory.predicate) == (request.subject, request.predicate))
        # System clocks may be UTC while source dates use another calendar.
        # Convert the reference instant, never the source's literal date roles.
        offsets = {r.memory.recorded_at.utcoffset() for r in records
                   if r.memory.modality in {"current_fact", "historical_fact"}
                   and r.content_status == "explicit" and r.polarity in {"affirmed", "negated"}
                   and not set(r.uncertainty_dimensions) & {"content", "condition", "modality"}
                   and r.condition_scope == ("unconditional" if request.condition is None else "conditional")
                   and r.memory.condition == request.condition
                   and (request.condition is None or request.condition in request.satisfied_conditions)}
        if len(offsets) > 1:
            raise ValueError("state-v1 requires one source calendar offset per slot")
        if offsets and request.reference_at is not None:
            request = TemporalRequest.model_validate(request.model_dump() | {
                "reference_at": request.reference_at.astimezone(timezone(next(iter(offsets))))})
        record_ids = {r.assertion_id for r in records}
        annotations = tuple(a for a in self.store.annotations(request.user_id, evaluated_at=request.evaluated_at,
                                                              known_as_of=request.known_as_of)
                            if a.assertion_id in record_ids)
        answer = TemporalResolver(self.store, annotations,
            single_valued_predicates=self.policy.config.single_valued_predicates,
            evidence_budget=self.evidence_budget, context_char_budget=self.context_char_budget).resolve(request)
        by_id = {a.assertion_id: a for a in annotations}
        inputs = tuple(StateInput(assertion_id=r.assertion_id, assertion_sha256=record_hash(r),
            annotation_sha256=record_hash(by_id[r.assertion_id]) if r.assertion_id in by_id else None) for r in records)
        return answer, inputs

    def preview_state(self, request):
        """Read-only answer; no implicit annotation backfill or legacy fallback."""
        with self.store.read_snapshot():
            return self._evaluate(request)[0]

    def evaluate(self, request):
        """Evaluate a state request inside the caller's read snapshot.

        Graph and presentation adapters use this public boundary instead of
        reaching into the private evaluator. The method does not append a
        decision or mutate storage; callers that need an auditable decision
        should use :meth:`query_state`.
        """
        return self._evaluate(request)

    def query_state(self, request, *, decision_id=None):
        """Answer and append its exact input set, evidence, uncertainty and rules."""
        with self.store.transaction():
            return self._decide(request, decision_id or "state_" + uuid4().hex)

    def _decide(self, request, decision_id):
        old = self.store.get_decision(decision_id)
        if old:
            if (old.resolution.request != request or old.policy_config != self.policy.config
                    or old.evidence_budget != self.evidence_budget or old.context_char_budget != self.context_char_budget):
                raise ValueError("state decision ID reused for another query")
            return old
        answer, inputs = self._evaluate(request)
        decision = StateDecision(decision_id=decision_id, recorded_at=self.store.now(), engine_sha256=engine_hash(),
            policy_config=self.policy.config, evidence_budget=self.evidence_budget,
            context_char_budget=self.context_char_budget, inputs=inputs, resolution=answer)
        return self.store.add_decision(decision)

    def ingest_batch(self, requests):
        validated = tuple(IngestRequest.model_validate_json(r.model_dump_json()) for r in requests)
        if len({r.request_id for r in validated}) != len(validated):
            raise ValueError("batch request IDs must be unique")
        if not validated:
            return ()
        with self.store.transaction():
            for request in validated:
                if request.candidate.predicate in self.policy.config.single_valued_predicates:
                    if not any(a.memory.fact_id == request.candidate.fact_id and a.episode_id == request.episode.episode_id
                               for a in self.store.assertions(request.episode.user_id, known_at=request.processed_at)):
                        raise ValueError("state ingestion requires a durable source assertion first")
            outcomes = tuple(self._ingest_in_transaction(r) for r in validated)
            slots = {}
            for request in validated:
                fact = request.candidate
                if (fact.predicate in self.policy.config.single_valued_predicates
                        and fact.modality in {"current_fact", "historical_fact"} and fact.condition is None):
                    slots[(request.episode.user_id, fact.subject, fact.predicate)] = request
            for (user, subject, predicate), request in slots.items():
                identity = "\n".join(r.request_id for r in validated) + repr((user, subject, predicate))
                decision_id = "update_state_" + sha256(identity.encode()).hexdigest()
                if self.store.get_decision(decision_id) is None:
                    query = TemporalRequest(user_id=user, subject=subject, predicate=predicate, mode="latest_known",
                        known_as_of=request.processed_at, reference_at=request.processed_at,
                        evaluated_at=self.store.now(), interpretation="reanalysis")
                    self._decide(query, decision_id)
            return outcomes
