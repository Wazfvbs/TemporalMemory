"""SQLite persistence for the independent backend.

The schema is intentionally new and self-contained. It never opens a legacy
TemporalMemory database and does not import the legacy package.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path

from temporal_memory_next.memory.models import (
    CommitResult, MemoryChange, MemoryChangeSet, MemoryContent, MemorySnapshot, MemoryVersion, MemoryView, SourceMessage,
    SourceQuote,
)


def stable_id(prefix: str, *parts: str) -> str:
    value = "\n".join(parts)
    return f"{prefix}_{sha256(value.encode('utf-8')).hexdigest()[:24]}"


class SQLiteStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self):
        with closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    source_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    message_at TEXT NOT NULL,
                    known_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_ids_json TEXT NOT NULL,
                    current_version_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS versions (
                    version_id TEXT PRIMARY KEY,
                    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
                    revision INTEGER NOT NULL,
                    content_json TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    source_ids_json TEXT NOT NULL,
                    previous_version_id TEXT,
                    source_quote_json TEXT,
                    source_observation TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id);
                CREATE INDEX IF NOT EXISTS idx_sources_session ON sources(session_id);
                """
            )

    @contextmanager
    def _transaction(self):
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_source(self, source: SourceMessage):
        """Retain immutable evidence independently of the memory transaction."""
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM sources WHERE source_id=?", (source.source_id,)
            ).fetchone()
            if existing is not None:
                if SourceMessage.model_validate_json(json.dumps(dict(existing))) != source:
                    raise ValueError("source_identity_conflict")
                return
            connection.execute(
                "INSERT INTO sources(source_id, session_id, text, message_at, known_at) VALUES(?,?,?,?,?)",
                (source.source_id, source.session_id, source.text, source.message_at.isoformat(), source.known_at.isoformat()),
            )

    def source(self, source_id: str) -> SourceMessage | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
        return SourceMessage.model_validate_json(json.dumps(dict(row))) if row else None

    def snapshot(self, session_id: str) -> tuple[MemoryView, ...]:
        """Inspect materialized rows; read_snapshot and M reconstruct direct support."""
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM memories WHERE session_id=? ORDER BY memory_id", (session_id,)).fetchall()
        return tuple(
            MemoryView(
                memory_id=row["memory_id"],
                content=MemoryContent.model_validate_json(row["content_json"]),
                status=row["status"],
                source_ids=tuple(json.loads(row["source_ids_json"])),
                version_ids=(row["current_version_id"],),
                current_version_id=row["current_version_id"],
                recorded_at=datetime.fromisoformat(row["recorded_at"]),
            )
            for row in rows
        )

    @staticmethod
    def _version(row) -> MemoryVersion:
        # A frozen database can be read before its first write with M3.
        quote = row["source_quote_json"] if "source_quote_json" in row.keys() else None
        raw_observation = row["source_observation"] if "source_observation" in row.keys() else None
        observation = None
        if raw_observation is not None:
            observation = (datetime.fromisoformat(raw_observation) if "T" in raw_observation
                           else date.fromisoformat(raw_observation))
        return MemoryVersion(
            version_id=row["version_id"], memory_id=row["memory_id"], revision=row["revision"],
            content=MemoryContent.model_validate_json(row["content_json"]), kind=row["kind"],
            recorded_at=datetime.fromisoformat(row["recorded_at"]),
            source_ids=tuple(json.loads(row["source_ids_json"])),
            previous_version_id=row["previous_version_id"],
            source_quote=SourceQuote.model_validate_json(quote) if quote is not None else None,
            source_observation=observation,
        )

    def versions(self, memory_id: str) -> tuple[MemoryVersion, ...]:
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM versions WHERE memory_id=? ORDER BY revision", (memory_id,)).fetchall()
        return tuple(self._version(row) for row in rows)

    def read_snapshot(self, session_id: str) -> MemorySnapshot:
        """Read versions and sources consistently; M owns visibility/adoption."""
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            rows = connection.execute(
                "SELECT v.* FROM versions v JOIN memories m ON m.memory_id=v.memory_id "
                "WHERE m.session_id=? ORDER BY v.memory_id, v.revision", (session_id,),
            ).fetchall()
            sources = connection.execute("SELECT * FROM sources WHERE session_id=?", (session_id,)).fetchall()
        return MemorySnapshot(
            versions=tuple(self._version(row) for row in rows),
            sources=tuple(SourceMessage.model_validate_json(json.dumps(dict(row))) for row in sources),
        )

    def commit(self, change_set: MemoryChangeSet) -> CommitResult:
        """Persist a complete change set on one connection and transaction."""
        memory_ids, version_ids = [], []
        with self._transaction() as connection:
            source = connection.execute(
                "SELECT text FROM sources WHERE source_id=? AND session_id=?",
                (change_set.source_id, change_set.session_id),
            ).fetchone()
            if source is None:
                raise ValueError("source_must_be_saved_in_change_session")
            # Upgrade old stores only on a write. BEGIN IMMEDIATE serializes
            # concurrent upgrades; a failed change rolls back the ALTER too.
            columns = {column["name"] for column in connection.execute("PRAGMA table_info(versions)")}
            if "source_quote_json" not in columns:
                connection.execute("ALTER TABLE versions ADD COLUMN source_quote_json TEXT")
            if "source_observation" not in columns:
                connection.execute("ALTER TABLE versions ADD COLUMN source_observation TEXT")
            for change in change_set.changes:
                memory_id, version_id = self._apply_change(connection, change, source["text"])
                memory_ids.append(memory_id)
                version_ids.append(version_id)
            result = CommitResult(change_set=change_set, memory_ids=tuple(memory_ids),
                                  version_ids=tuple(version_ids))
        return result

    def _apply_change(self, connection, change: MemoryChange, source_text: str) -> tuple[str, str]:
        proposal = change.proposal
        quote = proposal.evidence
        if quote.end > len(source_text) or source_text[quote.start:quote.end] != quote.text:
            raise ValueError("evidence_quote_does_not_match_source")
        observation = proposal.content.time.observed_at or proposal.content.time.observed_on
        observed = observation.isoformat() if observation is not None else None

        if change.kind == "add":
            memory_id = stable_id("memory", proposal.session_id, proposal.proposal_id)
            version_id = stable_id("version", memory_id, "1")
            source_ids = (proposal.source_id,)
            content_json = proposal.content.model_dump_json()
            connection.execute(
                "INSERT INTO memories VALUES(?,?,?,?,?,?,?)",
                (memory_id, proposal.session_id, content_json, "active", json.dumps(source_ids),
                 version_id, change.recorded_at.isoformat()),
            )
            connection.execute(
                "INSERT INTO versions(version_id, memory_id, revision, content_json, kind, recorded_at, "
                "source_ids_json, previous_version_id, source_quote_json, source_observation) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (version_id, memory_id, 1, content_json, change.kind, change.recorded_at.isoformat(),
                 json.dumps(source_ids), None, quote.model_dump_json(), observed),
            )
            return memory_id, version_id

        if not change.target_memory_id:
            raise ValueError("change_target_required")
        row = connection.execute(
            "SELECT * FROM memories WHERE memory_id=? AND session_id=?",
            (change.target_memory_id, change.session_id),
        ).fetchone()
        if row is None:
            raise ValueError("change_target_not_found")
        previous_version_id = row["current_version_id"]
        if change.expected_version_id is not None and previous_version_id != change.expected_version_id:
            raise ValueError("target_version_changed")
        previous_revision = connection.execute(
            "SELECT revision FROM versions WHERE version_id=?", (previous_version_id,)
        ).fetchone()["revision"]
        source_ids = tuple(dict.fromkeys((*json.loads(row["source_ids_json"]), proposal.source_id)))
        if change.kind == "merge":
            content_json = row["content_json"]
            status = row["status"]
        elif change.kind == "withdraw":
            content_json = row["content_json"]
            status = "withdrawn"
        else:
            content_json = proposal.content.model_dump_json()
            status = "active"
        version_id = stable_id("version", change.target_memory_id, str(previous_revision + 1), proposal.proposal_id)
        connection.execute(
            "INSERT INTO versions(version_id, memory_id, revision, content_json, kind, recorded_at, "
            "source_ids_json, previous_version_id, source_quote_json, source_observation) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (version_id, change.target_memory_id, previous_revision + 1, content_json, change.kind,
             change.recorded_at.isoformat(), json.dumps(source_ids), previous_version_id, quote.model_dump_json(), observed),
        )
        connection.execute(
            "UPDATE memories SET content_json=?, status=?, source_ids_json=?, current_version_id=?, recorded_at=? WHERE memory_id=?",
            (content_json, status, json.dumps(source_ids), version_id, change.recorded_at.isoformat(), change.target_memory_id),
        )
        return change.target_memory_id, version_id

    def now(self):
        return datetime.now(timezone.utc)
