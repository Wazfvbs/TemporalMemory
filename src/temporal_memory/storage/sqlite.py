"""SQLite persistence with explicit, atomic writes and immutable sources."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.contracts.updates import (
    FactRevision, IngestRequest, PendingMemory, UpdateOutcome,
)


def utc_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("system time must include a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class SQLiteStore:
    def __init__(self, path: str | Path = ":memory:", *, read_only: bool = False) -> None:
        self._read_only = read_only
        self._reading_snapshot = False
        location = Path(path).resolve().as_uri() + "?mode=ro" if read_only else str(path)
        self._connection = sqlite3.connect(location, isolation_level=None, uri=read_only)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        schema_version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        if read_only:
            if schema_version not in {1, 2}:
                self.close()
                raise ValueError("read-only access requires a TemporalMemory schema v1/v2 database")
            return
        if schema_version not in {0, 1, 2}:
            self.close()
            raise ValueError("unsupported database schema version")
        self._connection.executescript("""
            CREATE TABLE IF NOT EXISTS episodes (
                episode_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS episodes_user ON episodes(user_id);
            CREATE TRIGGER IF NOT EXISTS episodes_no_update
            BEFORE UPDATE ON episodes BEGIN
                SELECT RAISE(ABORT, 'episodes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS episodes_no_delete
            BEFORE DELETE ON episodes BEGIN
                SELECT RAISE(ABORT, 'episodes are immutable');
            END;
            CREATE TABLE IF NOT EXISTS facts (
                fact_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                source_episode_id TEXT NOT NULL REFERENCES episodes(episode_id),
                initial_payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS facts_user ON facts(user_id);
            CREATE TABLE IF NOT EXISTS updates (
                update_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                source_episode_id TEXT NOT NULL REFERENCES episodes(episode_id),
                created_at TEXT NOT NULL,
                request_payload TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                outcome_payload TEXT NOT NULL,
                accepted_fact_id TEXT REFERENCES facts(fact_id) DEFERRABLE INITIALLY DEFERRED,
                policy_version TEXT NOT NULL,
                action TEXT NOT NULL,
                resolves_request_id TEXT UNIQUE REFERENCES updates(update_id)
            );
            CREATE INDEX IF NOT EXISTS updates_user ON updates(user_id, created_at);
            CREATE TABLE IF NOT EXISTS fact_revisions (
                fact_id TEXT NOT NULL REFERENCES facts(fact_id),
                revision INTEGER NOT NULL CHECK(revision >= 1),
                written_at TEXT NOT NULL,
                update_id TEXT NOT NULL REFERENCES updates(update_id),
                payload TEXT NOT NULL,
                PRIMARY KEY(fact_id, revision),
                UNIQUE(fact_id, update_id)
            );
            CREATE TABLE IF NOT EXISTS fact_sources (
                fact_id TEXT NOT NULL REFERENCES facts(fact_id),
                episode_id TEXT NOT NULL REFERENCES episodes(episode_id),
                update_id TEXT NOT NULL REFERENCES updates(update_id),
                PRIMARY KEY(fact_id, episode_id)
            );
        """)
        if schema_version == 0:
            self._connection.execute("PRAGMA user_version = 1")
        for table in ("facts", "updates", "fact_revisions", "fact_sources"):
            for operation in ("UPDATE", "DELETE"):
                self._connection.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                    f"BEFORE {operation} ON {table} BEGIN "
                    "SELECT RAISE(ABORT, 'memory records are append-only'); END"
                )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._read_only:
            raise RuntimeError("read-only stores cannot start write transactions")
        if self._connection.in_transaction:
            raise RuntimeError("nested transactions are not supported")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._connection.execute("COMMIT")
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise

    def _require_transaction(self) -> None:
        if self._read_only:
            raise RuntimeError("read-only stores cannot write memory records")
        if self._reading_snapshot:
            raise RuntimeError("read snapshots cannot write memory records")
        if not self._connection.in_transaction:
            raise RuntimeError("writes require an explicit transaction")

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Keep several provenance reads on the same SQLite read snapshot."""
        if self._connection.in_transaction:
            raise RuntimeError("nested transactions are not supported")
        self._connection.execute("BEGIN")
        self._reading_snapshot = True
        try:
            yield
        finally:
            self._reading_snapshot = False
            # This context is read-only; never commit accidental writes.
            self._connection.execute("ROLLBACK")

    def add_episode(self, episode: Episode) -> None:
        self._require_transaction()
        # Revalidation also protects against unvalidated model_construct/copy.
        episode = Episode.model_validate_json(episode.model_dump_json())
        existing = self.get_episode(episode.episode_id)
        if existing is not None:
            if existing != episode:
                raise ValueError("episode ID already exists with different content")
            return
        self._connection.execute(
            "INSERT INTO episodes VALUES (?, ?, ?, ?)",
            (episode.episode_id, episode.user_id,
             utc_timestamp(episode.recorded_at), episode.model_dump_json()),
        )

    def get_episode(self, episode_id: str) -> Episode | None:
        row = self._connection.execute(
            "SELECT payload FROM episodes WHERE episode_id = ?", (episode_id,)
        ).fetchone()
        return Episode.model_validate_json(row["payload"]) if row else None

    def list_episodes(self, user_id: str) -> tuple[Episode, ...]:
        rows = self._connection.execute(
            "SELECT payload FROM episodes WHERE user_id = ? "
            "ORDER BY recorded_at, episode_id", (user_id,)
        ).fetchall()
        return tuple(Episode.model_validate_json(row["payload"]) for row in rows)

    def last_update_time(self, user_id: str) -> datetime | None:
        row = self._connection.execute(
            "SELECT MAX(created_at) AS latest FROM updates WHERE user_id = ?", (user_id,)
        ).fetchone()
        return datetime.fromisoformat(row["latest"]) if row["latest"] else None

    def get_fingerprint(self, update_id: str) -> str | None:
        row = self._connection.execute(
            "SELECT fingerprint FROM updates WHERE update_id = ?", (update_id,)
        ).fetchone()
        return row["fingerprint"] if row else None

    def get_request(self, update_id: str) -> IngestRequest | None:
        row = self._connection.execute(
            "SELECT request_payload FROM updates WHERE update_id = ?", (update_id,)
        ).fetchone()
        return IngestRequest.model_validate_json(row["request_payload"]) if row else None

    @staticmethod
    def _outcome(row: sqlite3.Row) -> UpdateOutcome:
        return UpdateOutcome.model_validate_json(row["outcome_payload"])

    def get_outcome(self, update_id: str) -> UpdateOutcome | None:
        row = self._connection.execute(
            "SELECT * FROM updates WHERE update_id = ?", (update_id,)
        ).fetchone()
        return self._outcome(row) if row else None

    def list_outcomes(self, user_id: str) -> tuple[UpdateOutcome, ...]:
        rows = self._connection.execute(
            "SELECT * FROM updates WHERE user_id = ? ORDER BY created_at, update_id", (user_id,)
        ).fetchall()
        return tuple(self._outcome(row) for row in rows)

    def validate_resolution(self, request: IngestRequest) -> None:
        if request.resolves_request_id is None:
            return
        previous = self.get_request(request.resolves_request_id)
        outcome = self.get_outcome(request.resolves_request_id)
        resolved = self._connection.execute(
            "SELECT 1 FROM updates WHERE resolves_request_id = ?", (request.resolves_request_id,)
        ).fetchone()
        if (
            previous is None or outcome is None
            or previous.episode.user_id != request.episode.user_id
            or outcome.event.action.value != "CONFIRM" or resolved
        ):
            raise ValueError("resolution must reference an unresolved CONFIRM for this user")
        keys = ("subject", "predicate", "condition", "modality", "object")
        if any(getattr(previous.candidate, key) != getattr(request.candidate, key) for key in keys):
            raise ValueError("resolution must address the same pending claim")

    def add_outcome(
        self, request: IngestRequest, fingerprint: str, outcome: UpdateOutcome
    ) -> None:
        self._require_transaction()
        resolved_id = (
            request.resolves_request_id if outcome.event.action.value != "CONFIRM" else None
        )
        self._connection.execute(
            "INSERT INTO updates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (request.request_id, request.episode.user_id, request.episode.episode_id,
             utc_timestamp(request.processed_at), request.model_dump_json(), fingerprint,
             outcome.model_dump_json(), outcome.accepted_fact_id,
             outcome.policy_version, outcome.event.action.value, resolved_id),
        )

    def pending(self, user_id: str) -> tuple[PendingMemory, ...]:
        rows = self._connection.execute(
            "SELECT u.* FROM updates u WHERE u.user_id = ? AND u.action = 'CONFIRM' "
            "AND NOT EXISTS (SELECT 1 FROM updates r WHERE r.resolves_request_id = u.update_id) "
            "ORDER BY u.created_at, u.update_id", (user_id,)
        ).fetchall()
        return tuple(PendingMemory(
            request=IngestRequest.model_validate_json(row["request_payload"]),
            outcome=self._outcome(row),
        ) for row in rows)

    def fact_exists(self, fact_id: str) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM facts WHERE fact_id = ?", (fact_id,)
        ).fetchone() is not None

    def add_fact(self, fact: MemoryFact, user_id: str, update_id: str) -> None:
        self._require_transaction()
        source = self.get_episode(fact.source_episode_id)
        if source is None or source.user_id != user_id:
            raise ValueError("fact source is missing or belongs to a different user")
        self._connection.execute(
            "INSERT INTO facts VALUES (?, ?, ?, ?)",
            (fact.fact_id, user_id, fact.source_episode_id, fact.model_dump_json()),
        )
        self.append_revision(fact, update_id)

    def append_revision(self, fact: MemoryFact, update_id: str) -> None:
        self._require_transaction()
        fact = MemoryFact.model_validate_json(fact.model_dump_json())
        row = self._connection.execute(
            "SELECT * FROM facts WHERE fact_id = ?", (fact.fact_id,)
        ).fetchone()
        update = self._connection.execute(
            "SELECT * FROM updates WHERE update_id = ?", (update_id,)
        ).fetchone()
        if row is None or update is None or row["user_id"] != update["user_id"]:
            raise ValueError("revision requires a stored fact and update for the same user")
        original = MemoryFact.model_validate_json(row["initial_payload"])
        mutable = {"valid_to", "retired_at", "status"}
        if fact.model_dump(exclude=mutable) != original.model_dump(exclude=mutable):
            raise ValueError("a revision cannot change the original claim or source")
        revisions = self.history(fact.fact_id)
        if revisions and utc_timestamp(revisions[-1].written_at) > update["created_at"]:
            raise ValueError("revision time cannot move backwards")
        self._connection.execute(
            "INSERT INTO fact_revisions VALUES (?, ?, ?, ?, ?)",
            (fact.fact_id, len(revisions) + 1, update["created_at"], update_id, fact.model_dump_json()),
        )

    @staticmethod
    def _revision(row: sqlite3.Row) -> FactRevision:
        return FactRevision(
            fact=MemoryFact.model_validate_json(row["payload"]), revision=row["revision"],
            written_at=datetime.fromisoformat(row["written_at"]), update_id=row["update_id"],
        )

    def history(self, fact_id: str) -> tuple[FactRevision, ...]:
        rows = self._connection.execute(
            "SELECT * FROM fact_revisions WHERE fact_id = ? ORDER BY revision", (fact_id,)
        ).fetchall()
        return tuple(self._revision(row) for row in rows)

    def list_latest(
        self, user_id: str, *, known_at: datetime | None = None
    ) -> tuple[MemoryFact, ...]:
        return tuple(item.fact for item in self.list_latest_revisions(user_id, known_at=known_at))

    def list_latest_revisions(
        self, user_id: str, *, known_at: datetime | None = None
    ) -> tuple[FactRevision, ...]:
        params: list[str] = [user_id]
        condition = ""
        if known_at is not None:
            condition = "AND r.written_at <= ? "
            params.append(utc_timestamp(known_at))
        rows = self._connection.execute(
            "SELECT r.* FROM fact_revisions r JOIN facts f ON f.fact_id = r.fact_id "
            "WHERE f.user_id = ? " + condition + "ORDER BY r.fact_id, r.revision DESC", params,
        ).fetchall()
        latest: dict[str, FactRevision] = {}
        for row in rows:
            if row["fact_id"] not in latest:
                latest[row["fact_id"]] = self._revision(row)
        return tuple(latest.values())

    def add_source(self, fact_id: str, episode_id: str, update_id: str) -> None:
        self._require_transaction()
        fact = self._connection.execute(
            "SELECT user_id FROM facts WHERE fact_id = ?", (fact_id,)
        ).fetchone()
        source = self.get_episode(episode_id)
        update = self._connection.execute(
            "SELECT user_id, source_episode_id FROM updates WHERE update_id = ?", (update_id,)
        ).fetchone()
        if (
            fact is None or source is None or update is None
            or fact["user_id"] != source.user_id or update["user_id"] != source.user_id
            or update["source_episode_id"] != episode_id
        ):
            raise ValueError("source link must refer to this update and user's fact")
        self._connection.execute(
            "INSERT OR IGNORE INTO fact_sources VALUES (?, ?, ?)", (fact_id, episode_id, update_id)
        )

    def sources(self, fact_id: str, *, known_at: datetime | None = None) -> tuple[Episode, ...]:
        params: list[str] = [fact_id]
        condition = ""
        if known_at is not None:
            condition = "AND u.created_at <= ? "
            params.append(utc_timestamp(known_at))
        rows = self._connection.execute(
            "SELECT e.payload FROM fact_sources s JOIN episodes e ON e.episode_id = s.episode_id "
            "JOIN updates u ON u.update_id = s.update_id WHERE s.fact_id = ? "
            + condition + "ORDER BY u.created_at, e.episode_id", params,
        ).fetchall()
        return tuple(Episode.model_validate_json(row["payload"]) for row in rows)

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> SQLiteStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
