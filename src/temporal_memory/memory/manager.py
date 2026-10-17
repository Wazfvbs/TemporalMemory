"""Transactional memory evolution over validated semantic analysis."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256

from temporal_memory.contracts import MemoryFact, UpdateAction, UpdateEvent
from temporal_memory.memory.models import IngestRequest, PolicyConfig, UpdateOutcome
from temporal_memory.memory.policy import ConservativePolicy
from temporal_memory.retrieval import CandidateRetriever
from temporal_memory.storage import SQLiteStore


@dataclass(frozen=True)
class TemporalQuery:
    certain: tuple[MemoryFact, ...]
    uncertain: tuple[MemoryFact, ...]


def revised(fact: MemoryFact, **changes: object) -> MemoryFact:
    # model_copy(update=...) skips validation, so revalidate the full record.
    return MemoryFact.model_validate(fact.model_dump() | changes)


class MemoryManager:
    def __init__(
        self, store: SQLiteStore, config: PolicyConfig | None = None,
        retriever: CandidateRetriever | None = None,
    ) -> None:
        self.store = store
        self.policy = ConservativePolicy(config or PolicyConfig())
        self.retriever = retriever or CandidateRetriever()

    def ingest(self, request: IngestRequest) -> UpdateOutcome:
        return self.ingest_batch((request,))[0]

    def ingest_batch(self, requests) -> tuple[UpdateOutcome, ...]:
        # All candidates are validated before any source or fact is written.
        validated = tuple(IngestRequest.model_validate_json(request.model_dump_json()) for request in requests)
        if len({request.request_id for request in validated}) != len(validated):
            raise ValueError("batch request IDs must be unique")
        if not validated:
            return ()
        with self.store.transaction():
            return tuple(self._ingest_in_transaction(request) for request in validated)

    def _ingest_in_transaction(self, request: IngestRequest) -> UpdateOutcome:
        fingerprint = sha256(request.model_dump_json().encode("utf-8")).hexdigest()
        user_id = request.episode.user_id
        candidate = request.candidate
        previous = self.store.get_outcome(request.request_id)
        if previous is not None:
            if self.store.get_fingerprint(request.request_id) != fingerprint:
                # Older stored requests omitted the new optional provenance
                # fields. Compare validated records before rejecting a replay.
                if self.store.get_request(request.request_id) != request:
                    raise ValueError("request ID reused with different content")
            return previous
        latest_time = self.store.last_update_time(user_id)
        if latest_time is not None and request.processed_at < latest_time:
            raise ValueError("system write time cannot move backwards")
        self.store.validate_resolution(request)
        if self.store.fact_exists(candidate.fact_id):
            raise ValueError("new requests must use a new candidate fact ID")
        snapshot = self.store.list_latest(user_id)
        known_ids = {fact.fact_id for fact in snapshot}
        hashes = {fact.fact_id: sha256(fact.model_dump_json().encode("utf-8")).hexdigest() for fact in snapshot}
        if any(hashes.get(item.fact_id) != item.payload_sha256 for item in request.analysis_snapshot):
            raise ValueError("analysis snapshot is stale; prepare the model request again")
        if any(item.fact_id not in known_ids for item in request.analysis.relations):
            raise ValueError("relation assessment refers to a missing or foreign fact")
        recalled = self.retriever.retrieve(candidate, snapshot)
        recalled_ids = {fact.fact_id for fact in recalled.candidates}
        if not recalled_ids <= known_ids:
            raise ValueError("retriever returned a missing or foreign fact")
        # The write boundary independently preserves complete attribute
        # recall, including every fact referenced by semantic analysis.
        recalled_ids.update(f.fact_id for f in snapshot if (
            f.subject == candidate.subject and f.predicate == candidate.predicate
        ))
        recalled_ids.update(item.fact_id for item in request.analysis.relations)
        if request.analysis.target_fact_id in known_ids:
            recalled_ids.add(request.analysis.target_fact_id)
        candidates = tuple(f for f in snapshot if f.fact_id in recalled_ids)
        decision = self.policy.decide(request, candidates)
        action = decision.action
        accepted_id = None
        if action in {UpdateAction.ADD, UpdateAction.COEXIST, UpdateAction.SUPERSEDE}:
            accepted_id = candidate.fact_id
        elif action is UpdateAction.MERGE:
            accepted_id = decision.affected_fact_ids[0]
        event = UpdateEvent(
            **decision.model_dump(), update_id=request.request_id,
            new_fact_id=(candidate.fact_id if accepted_id == candidate.fact_id else None),
            model_version=request.analysis.model_version, created_at=request.processed_at,
            approved=action not in {UpdateAction.CONFIRM, UpdateAction.IGNORE},
        )
        outcome = UpdateOutcome(
            event=event, accepted_fact_id=accepted_id, policy_version=self.policy.config.version,
            policy_config=self.policy.config,
        )
        self.store.add_episode(request.episode)
        self.store.add_outcome(request, fingerprint, outcome)

        if action is UpdateAction.SUPERSEDE:
            target = next(f for f in snapshot if f.fact_id == decision.affected_fact_ids[0])
            assert candidate.valid_from is not None  # enforced by policy
            retired = revised(
                target, valid_to=candidate.valid_from - timedelta(days=1),
                retired_at=request.processed_at,
                status="cancelled" if request.analysis.intent == "cancel" else "historical",
            )
            self.store.append_revision(retired, request.request_id)
            candidate = revised(candidate, supersedes_fact_id=target.fact_id)
        if action in {UpdateAction.ADD, UpdateAction.COEXIST, UpdateAction.SUPERSEDE}:
            self.store.add_fact(candidate, user_id, request.request_id)
        if accepted_id is not None:
            self.store.add_source(accepted_id, request.episode.episode_id, request.request_id)
        return outcome

    def accepted(self, user_id: str, *, known_at: datetime | None = None) -> tuple[MemoryFact, ...]:
        """Latest unretired assertions, not a guarantee of real-world validity."""

        return tuple(fact for fact in self.store.list_latest(user_id, known_at=known_at)
                     if fact.retired_at is None)

    def at(
        self, user_id: str, day: date, *, known_at: datetime | None = None
    ) -> TemporalQuery:
        """Date-valid assertions, with unknown bounds explicitly separated."""

        certain, uncertain = [], []
        for fact in self.store.list_latest(user_id, known_at=known_at):
            validity = fact.contains(day)
            if validity is True:
                certain.append(fact)
            elif validity is None:
                uncertain.append(fact)
        return TemporalQuery(tuple(certain), tuple(uncertain))

    def lineage(self, user_id: str, fact_id: str) -> tuple[MemoryFact, ...]:
        by_id = {fact.fact_id: fact for fact in self.store.list_latest(user_id)}
        if fact_id not in by_id:
            return ()
        result, visited = [], set()
        current: str | None = fact_id
        while current is not None:
            if current in visited or current not in by_id:
                raise ValueError("broken or cyclic replacement lineage")
            visited.add(current)
            fact = by_id[current]
            result.append(fact)
            current = fact.supersedes_fact_id
        return tuple(result)
