"""Explicit, additive extension to assertion schema v2; no legacy row changes."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from temporal_memory.contracts.layered import parse_assertion
from temporal_memory.contracts import UpdateAction
from temporal_memory.contracts.state import StateDecision
from temporal_memory.contracts.temporal import TemporalAnnotation
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.storage.sqlite import utc_timestamp
from temporal_memory.temporal.annotations import annotate, record_hash
from temporal_memory.temporal.semantics import TemporalResolver


def engine_hash():
    import temporal_memory.temporal.annotations as annotations
    import temporal_memory.temporal.semantics as semantics
    import temporal_memory.temporal.assertion_history as history
    import temporal_memory.temporal.dates as dates
    import temporal_memory.contracts.temporal as contracts
    return sha256(b"\n".join(Path(module.__file__).read_bytes()
                            for module in (annotations, semantics, history, dates, contracts))).hexdigest()


class FrozenStateView:
    """Replays a decision's actual input set, including then-unselected evidence."""
    def __init__(self, store, records):
        self.store, self.records = store, records

    def assertions(self, user_id, *, known_at):
        return tuple(r for r in self.records if r.user_id == user_id and r.known_at <= known_at)

    def get_episode(self, episode_id):
        return self.store.get_episode(episode_id)


class StateStore(AssertionStore):
    def __init__(self, path=":memory:", *, read_only=False, clock=None):
        super().__init__(path, read_only=read_only)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        present = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='temporal_state_extension'").fetchone()
        if present:
            versions = [row[0] for row in self._connection.execute("SELECT version FROM temporal_state_extension")]
            if versions != [1]:
                self.close()
                raise ValueError("unsupported temporal state extension")
            return
        if read_only:
            self.close()
            raise ValueError("database has no temporal state extension; migrate an explicit copy first")
        with self.transaction():
            self._connection.execute("CREATE TABLE temporal_state_extension (version INTEGER PRIMARY KEY CHECK(version=1))")
            self._connection.execute("INSERT INTO temporal_state_extension VALUES (1)")
            self._connection.execute("CREATE TABLE temporal_annotations (assertion_id TEXT NOT NULL REFERENCES assertions(assertion_id), "
                "rule_version TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(assertion_id, rule_version))")
            self._connection.execute("CREATE TABLE state_decisions (decision_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                "recorded_at TEXT NOT NULL, payload TEXT NOT NULL)")
            self._connection.execute("CREATE INDEX state_decisions_user ON state_decisions(user_id, recorded_at)")
            self._connection.execute("CREATE TABLE state_decision_inputs (decision_id TEXT NOT NULL REFERENCES state_decisions(decision_id), "
                "assertion_id TEXT NOT NULL REFERENCES assertions(assertion_id), PRIMARY KEY(decision_id, assertion_id))")
            for table in ("temporal_state_extension", "temporal_annotations", "state_decisions", "state_decision_inputs"):
                for operation in ("UPDATE", "DELETE"):
                    self._connection.execute(f"CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table} "
                        "BEGIN SELECT RAISE(ABORT, 'temporal state records are append-only'); END")

    def now(self):
        instant = self.clock()
        utc_timestamp(instant)  # reject naive clocks
        return instant

    def add_assertion(self, record):
        super().add_assertion(record)
        self.ensure_annotation(record)

    def add_outcome(self, request, fingerprint, outcome):
        if (outcome.event.action == UpdateAction.SUPERSEDE
                and request.candidate.modality in {"current_fact", "historical_fact"}):
            raise ValueError("state storage forbids implicit factual cutoff; use StateMemoryManager")
        return super().add_outcome(request, fingerprint, outcome)

    def ensure_annotation(self, record):
        self._require_transaction()
        record = parse_assertion(record.model_dump_json())
        old = self._connection.execute("SELECT payload FROM temporal_annotations WHERE assertion_id=? AND rule_version=?",
                                       (record.assertion_id, "source-time-v1")).fetchone()
        if old:
            item = TemporalAnnotation.model_validate_json(old[0])
            if item != annotate(record, self.get_episode(record.episode_id), created_at=item.created_at):
                raise ValueError("annotation source mismatch")
            return item
        now = self.now()
        previous = self._connection.execute("SELECT max(t.created_at) FROM temporal_annotations t "
            "JOIN assertions a ON a.assertion_id=t.assertion_id WHERE a.user_id=?", (record.user_id,)).fetchone()[0]
        if previous is not None and utc_timestamp(now) < previous:
            raise ValueError("annotation clock cannot move backwards")
        item = annotate(record, self.get_episode(record.episode_id), created_at=now)
        self._connection.execute("INSERT INTO temporal_annotations VALUES (?,?,?,?)",
            (item.assertion_id, item.rule_version, utc_timestamp(item.created_at), item.model_dump_json()))
        return item

    def annotate_existing(self, user_id):
        """Explicit backfill at today's clock; never copy old known_at as creation time."""
        with self.transaction():
            return tuple(self.ensure_annotation(r) for r in self.assertions(user_id))

    def annotations(self, user_id, *, evaluated_at, known_as_of=None):
        condition, args = "", [user_id, utc_timestamp(evaluated_at)]
        if known_as_of is not None:
            condition = " AND a.known_at<=?"
            args.append(utc_timestamp(known_as_of))
        rows = self._connection.execute("SELECT t.payload FROM temporal_annotations t JOIN assertions a "
            "ON a.assertion_id=t.assertion_id WHERE a.user_id=? AND t.created_at<=?" + condition +
            " ORDER BY a.assertion_id", args).fetchall()
        return tuple(TemporalAnnotation.model_validate_json(row[0]) for row in rows)

    def get_decision(self, decision_id):
        row = self._connection.execute("SELECT payload FROM state_decisions WHERE decision_id=?", (decision_id,)).fetchone()
        return StateDecision.model_validate_json(row[0]) if row else None

    def decisions(self, user_id, *, recorded_as_of=None):
        condition, args = "", [user_id]
        if recorded_as_of is not None:
            condition = " AND recorded_at<=?"
            args.append(utc_timestamp(recorded_as_of))
        rows = self._connection.execute("SELECT payload FROM state_decisions WHERE user_id=?" + condition +
                                        " ORDER BY recorded_at,rowid", args).fetchall()
        return tuple(StateDecision.model_validate_json(row[0]) for row in rows)

    def replay_decision(self, decision):
        if not self._connection.in_transaction:
            with self.read_snapshot():
                return self._replay_decision(decision)
        return self._replay_decision(decision)

    def _replay_decision(self, decision):
        decision = StateDecision.model_validate_json(decision.model_dump_json())
        if decision.engine_sha256 != engine_hash():
            raise ValueError("state engine changed; replay with the archived implementation")
        query = decision.resolution.request
        available = {r.assertion_id: r for r in self.assertions(query.user_id, known_at=query.known_as_of)}
        annotations = {a.assertion_id: a for a in self.annotations(query.user_id, evaluated_at=query.evaluated_at,
                                                                 known_as_of=query.known_as_of)}
        records, selected_annotations = [], []
        for frozen in decision.inputs:
            record = available.get(frozen.assertion_id)
            if record is None or record_hash(record) != frozen.assertion_sha256:
                raise ValueError("frozen decision uses missing, foreign, future or altered evidence")
            if (record.memory.subject, record.memory.predicate) != (query.subject, query.predicate):
                raise ValueError("frozen decision uses another state slot")
            item = annotations.get(frozen.assertion_id)
            if frozen.annotation_sha256 is not None:
                if item is None or record_hash(item) != frozen.annotation_sha256:
                    raise ValueError("frozen annotation is missing or altered")
                selected_annotations.append(item)
            records.append(record)
        answer = TemporalResolver(FrozenStateView(self, records), selected_annotations,
            single_valued_predicates=decision.policy_config.single_valued_predicates,
            evidence_budget=decision.evidence_budget, context_char_budget=decision.context_char_budget).resolve(query)
        if answer != decision.resolution:
            raise ValueError("stored state decision does not reproduce its evidence")
        return answer

    def add_decision(self, decision):
        self._require_transaction()
        decision = StateDecision.model_validate_json(decision.model_dump_json())
        if decision.recorded_at > self.now():
            raise ValueError("cannot record a future state decision")
        old = self.get_decision(decision.decision_id)
        if old:
            if old != decision:
                raise ValueError("state decision ID reused with different content")
            return old
        query = decision.resolution.request
        complete = {r.assertion_id for r in self.assertions(query.user_id, known_at=query.known_as_of)
                    if (r.memory.subject, r.memory.predicate) == (query.subject, query.predicate)}
        if complete != {item.assertion_id for item in decision.inputs}:
            raise ValueError("state decision must freeze the complete visible slot, including competing inputs")
        annotations = {a.assertion_id: a for a in self.annotations(query.user_id, evaluated_at=query.evaluated_at,
                                                                 known_as_of=query.known_as_of)}
        for frozen in decision.inputs:
            item = annotations.get(frozen.assertion_id)
            if frozen.annotation_sha256 != (record_hash(item) if item is not None else None):
                raise ValueError("state decision must freeze every available annotation")
        self.replay_decision(decision)
        self._connection.execute("INSERT INTO state_decisions VALUES (?,?,?,?)", (decision.decision_id,
            decision.resolution.request.user_id, utc_timestamp(decision.recorded_at), decision.model_dump_json()))
        self._connection.executemany("INSERT INTO state_decision_inputs VALUES (?,?)",
            [(decision.decision_id, item.assertion_id) for item in decision.inputs])
        return decision
