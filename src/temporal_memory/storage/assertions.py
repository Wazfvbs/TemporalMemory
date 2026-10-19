"""Opt-in additive schema v2. Existing fact/revision tables retain their contracts."""

from __future__ import annotations

from datetime import datetime

from temporal_memory.contracts.assertions import AssertionRecord, DerivedInterval, ModelAttemptRecord, ProcessingEvent, validate_assertion_grounding
from temporal_memory.storage.sqlite import SQLiteStore, utc_timestamp
from temporal_memory.contracts.layered import parse_assertion, validate_layered_grounding


class AssertionStore(SQLiteStore):
    def __init__(self, path=":memory:", *, read_only=False):
        super().__init__(path, read_only=read_only)
        self.assertion_schema = self._connection.execute("PRAGMA user_version").fetchone()[0] == 2
        if read_only or self.assertion_schema:
            return
        with self.transaction():
            for table, key, extra in (
                ("processing_events", "event_id", "run_id TEXT NOT NULL, occurred_at TEXT NOT NULL,"),
                ("model_attempts", "attempt_id", "run_id TEXT NOT NULL, written_at TEXT NOT NULL,"),
                ("assertions", "assertion_id", "known_at TEXT NOT NULL,"),
            ):
                self._connection.execute(f"CREATE TABLE {table} ({key} TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                    f"episode_id TEXT NOT NULL REFERENCES episodes(episode_id), {extra} payload TEXT NOT NULL)")
                self._connection.execute(f"CREATE INDEX {table}_user ON {table}(user_id)")
            self._connection.execute("CREATE TABLE derivations (derivation_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, known_at TEXT NOT NULL, payload TEXT NOT NULL)")
            self._connection.execute("CREATE TABLE derivation_sources (derivation_id TEXT NOT NULL REFERENCES derivations(derivation_id), "
                "assertion_id TEXT NOT NULL REFERENCES assertions(assertion_id), PRIMARY KEY(derivation_id, assertion_id))")
            for table in ("processing_events", "model_attempts", "assertions", "derivations", "derivation_sources"):
                for operation in ("UPDATE", "DELETE"):
                    self._connection.execute(f"CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table} "
                        "BEGIN SELECT RAISE(ABORT, 'assertion records are append-only'); END")
            self._connection.execute("PRAGMA user_version = 2")
        self.assertion_schema = True

    def _source(self, record):
        self._require_transaction()
        episode = self.get_episode(record.episode_id)
        if episode is None or episode.user_id != record.user_id:
            raise ValueError("record source is missing or belongs to another user")
        return episode

    def add_processing_event(self, record: ProcessingEvent):
        record = ProcessingEvent.model_validate_json(record.model_dump_json())
        episode = self._source(record)
        if record.occurred_at < max(episode.created_at, episode.recorded_at):
            raise ValueError("processing precedes source")
        self._connection.execute("INSERT INTO processing_events VALUES (?, ?, ?, ?, ?, ?)",
            (record.event_id, record.user_id, record.episode_id, record.run_id, utc_timestamp(record.occurred_at), record.model_dump_json()))

    def add_attempt(self, record: ModelAttemptRecord):
        record = ModelAttemptRecord.model_validate_json(record.model_dump_json())
        episode = self._source(record)
        if record.written_at < max(episode.created_at, episode.recorded_at):
            raise ValueError("attempt precedes source")
        self._connection.execute("INSERT INTO model_attempts VALUES (?, ?, ?, ?, ?, ?)",
            (record.attempt_id, record.user_id, record.episode_id, record.run_id, utc_timestamp(record.written_at), record.model_dump_json()))

    def add_assertion(self, record: AssertionRecord):
        record = parse_assertion(record.model_dump_json())
        episode = self._source(record)
        if record.memory.recorded_at != episode.recorded_at or record.known_at < episode.created_at:
            raise ValueError("assertion has inconsistent source time")
        validate_layered_grounding(record, episode.source_text)
        previous = self._connection.execute("SELECT payload FROM assertions WHERE assertion_id = ?", (record.assertion_id,)).fetchone()
        if previous:
            if parse_assertion(previous["payload"]) != record:
                raise ValueError("assertion ID reused with different content")
            return
        self._connection.execute("INSERT INTO assertions VALUES (?, ?, ?, ?, ?)",
            (record.assertion_id, record.user_id, record.episode_id, utc_timestamp(record.known_at), record.model_dump_json()))

    def assertions(self, user_id, *, known_at: datetime | None = None):
        if not self.assertion_schema:
            return ()
        query = "SELECT payload FROM assertions WHERE user_id = ?"
        params = [user_id]
        if known_at is not None:
            query += " AND known_at <= ?"
            params.append(utc_timestamp(known_at))
        rows = self._connection.execute(query + " ORDER BY known_at, assertion_id", params).fetchall()
        return tuple(parse_assertion(r["payload"]) for r in rows)

    def attempts(self, user_id):
        if not self.assertion_schema:
            return ()
        return tuple(ModelAttemptRecord.model_validate_json(r["payload"]) for r in self._connection.execute(
            "SELECT payload FROM model_attempts WHERE user_id = ? ORDER BY written_at, rowid", (user_id,)))

    def processing_events(self, user_id):
        if not self.assertion_schema:
            return ()
        return tuple(ProcessingEvent.model_validate_json(r["payload"]) for r in self._connection.execute(
            "SELECT payload FROM processing_events WHERE user_id = ? ORDER BY occurred_at, rowid", (user_id,)))

    def add_derivation(self, record: DerivedInterval, *, single_valued_predicates):
        self._require_transaction()
        record = DerivedInterval.model_validate_json(record.model_dump_json())
        visible = {a.assertion_id for a in self.assertions(record.user_id, known_at=record.known_at)}
        if not set(record.source_assertion_ids) <= visible:
            raise ValueError("derivation uses foreign or future assertions")
        from temporal_memory.temporal.assertion_history import bounded_transitions
        proofs = bounded_transitions(self.assertions(record.user_id, known_at=record.known_at),
                                     single_valued_predicates=single_valued_predicates)
        if record not in proofs:
            raise ValueError("derivation does not match its source proof")
        previous = self._connection.execute("SELECT payload FROM derivations WHERE derivation_id = ?", (record.derivation_id,)).fetchone()
        if previous:
            if DerivedInterval.model_validate_json(previous["payload"]) != record:
                raise ValueError("derivation ID reused")
            return
        self._connection.execute("INSERT INTO derivations VALUES (?, ?, ?, ?)",
            (record.derivation_id, record.user_id, utc_timestamp(record.known_at), record.model_dump_json()))
        self._connection.executemany("INSERT INTO derivation_sources VALUES (?, ?)",
            [(record.derivation_id, sid) for sid in record.source_assertion_ids])

    def derivations(self, user_id, *, known_at: datetime):
        if not self.assertion_schema:
            return ()
        return tuple(DerivedInterval.model_validate_json(r["payload"]) for r in self._connection.execute(
            "SELECT payload FROM derivations WHERE user_id = ? AND known_at <= ? ORDER BY known_at, derivation_id",
            (user_id, utc_timestamp(known_at))))
