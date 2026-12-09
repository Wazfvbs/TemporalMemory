"""SQLite persistence for the independent backend.

The schema is intentionally new and self-contained. It never opens a legacy
TemporalMemory database and does not import the legacy package.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import NamedTuple

from .clarifications import ClarificationStorage
from .sqlite_wal import enable_wal

from temporal_memory_next.memory.models import (
    CommitResult, MemoryChange, MemoryChangeSet, MemoryContent, MemorySnapshot, MemoryVersion, MemoryView, SourceMessage,
    SourceQuote,
)


def stable_id(prefix: str, *parts: str) -> str:
    value = "\n".join(parts)
    return f"{prefix}_{sha256(value.encode('utf-8')).hexdigest()[:24]}"


class _SnapshotSignature(NamedTuple):
    sources_total: int
    sources_max_rowid: int
    versions_total: int
    versions_max_rowid: int


@dataclass(frozen=True)
class _SnapshotCacheEntry:
    signature: _SnapshotSignature
    versions_by_memory: dict[str, tuple[MemoryVersion, ...]]
    snapshot: MemorySnapshot


class SQLiteStore(ClarificationStorage):
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._cache_lock = Lock()
        self._snapshot_cache: dict[str, _SnapshotCacheEntry] = {}
        self._clarification_cache = {}
        self._clarification_signatures = {}
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self):
        is_new = not self.path.exists() or self.path.stat().st_size == 0
        schema = {
            "sources": """CREATE TABLE IF NOT EXISTS sources (
                source_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                text TEXT NOT NULL,
                message_at TEXT NOT NULL,
                known_at TEXT NOT NULL
            )""",
            "memories": """CREATE TABLE IF NOT EXISTS memories (
                memory_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                content_json TEXT NOT NULL,
                status TEXT NOT NULL,
                source_ids_json TEXT NOT NULL,
                current_version_id TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            )""",
            "versions": """CREATE TABLE IF NOT EXISTS versions (
                version_id TEXT PRIMARY KEY,
                memory_id TEXT NOT NULL REFERENCES memories(memory_id),
                revision INTEGER NOT NULL,
                content_json TEXT NOT NULL,
                kind TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                source_ids_json TEXT NOT NULL,
                previous_version_id TEXT,
                source_quote_json TEXT,
                source_observation TEXT,
                target_version_id TEXT
            )""",
            "idx_memories_session": "CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id)",
            "idx_sources_session": "CREATE INDEX IF NOT EXISTS idx_sources_session ON sources(session_id)",
        }
        with closing(self._connect()) as connection, connection:
            if is_new:
                self._wal = enable_wal(connection)
                connection.execute("PRAGMA synchronous = NORMAL")
                schema["idx_versions_memory_revision"] = (
                    "CREATE INDEX IF NOT EXISTS idx_versions_memory_revision ON versions(memory_id, revision)")
            else:
                self._wal = connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            existing = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
            if schema.keys() <= existing:
                return
            connection.execute("BEGIN IMMEDIATE")
            for name, statement in schema.items():
                if name not in existing:
                    connection.execute(statement)

    @contextmanager
    def _transaction(self):
        connection = self._connect()
        try:
            # Unlike journal_mode, synchronous is local to each write connection.
            if self._wal:
                connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_evidence_pages(self, session_id: str, pages: dict[str, str]):
        """Materialized query output. Reading a continuation never reruns the query."""
        with self._transaction() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS evidence_pages("
                               "session_id TEXT NOT NULL, cursor TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            connection.executemany("INSERT INTO evidence_pages(session_id,cursor,payload) VALUES(?,?,?)",
                                   [(session_id, cursor, payload) for cursor, payload in pages.items()])

    def read_evidence_page(self, session_id: str, cursor: str) -> str:
        with closing(self._connect()) as connection:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_pages'").fetchone():
                row = connection.execute("SELECT payload FROM evidence_pages WHERE session_id=? AND cursor=?",
                                         (session_id, cursor)).fetchone()
                if row:
                    return row["payload"]
        raise KeyError(cursor)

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
            target_version_id=row["target_version_id"] if "target_version_id" in row.keys() else None,
            source_quote=SourceQuote.model_validate_json(quote) if quote is not None else None,
            source_observation=observation,
        )

    def versions(self, memory_id: str) -> tuple[MemoryVersion, ...]:
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM versions WHERE memory_id=? ORDER BY revision", (memory_id,)).fetchall()
        return tuple(self._version(row) for row in rows)

    def read_snapshot(self, session_id: str) -> MemorySnapshot:
        """Read versions and sources consistently; M owns visibility/adoption."""
        with self._cache_lock:
            cached = self._snapshot_cache.get(session_id)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN")
            # Separate aggregates let SQLite count and seek the last rowid without scanning every row.
            signature = _SnapshotSignature(
                *connection.execute("SELECT (SELECT COUNT(*) FROM sources), "
                                    "COALESCE((SELECT MAX(rowid) FROM sources), 0)").fetchone(),
                *connection.execute("SELECT (SELECT COUNT(*) FROM versions), "
                                    "COALESCE((SELECT MAX(rowid) FROM versions), 0)").fetchone(),
            )
            if cached is not None and signature == cached.signature:
                return cached.snapshot
            if cached is None or any(new < old for new, old in zip(signature, cached.signature)):
                source_rows = connection.execute(
                    "SELECT * FROM sources WHERE session_id=? ORDER BY rowid", (session_id,))
                version_rows = connection.execute(
                    "SELECT v.* FROM versions v JOIN memories m ON m.memory_id=v.memory_id "
                    "WHERE m.session_id=? ORDER BY v.memory_id, v.revision", (session_id,))
                base = None
            else:
                source_rows = version_rows = ()
                if signature.sources_max_rowid > cached.signature.sources_max_rowid:
                    source_rows = connection.execute(
                        "SELECT * FROM sources WHERE session_id=? AND rowid>? ORDER BY rowid",
                        (session_id, cached.signature.sources_max_rowid))
                if signature.versions_max_rowid > cached.signature.versions_max_rowid:
                    version_rows = connection.execute(
                        "SELECT v.* FROM versions v CROSS JOIN memories m ON m.memory_id=v.memory_id "
                        "WHERE v.rowid>? AND m.session_id=? ORDER BY v.rowid",
                        (cached.signature.versions_max_rowid, session_id))
                base = cached
            sources = tuple(SourceMessage.model_validate_json(json.dumps(dict(row))) for row in source_rows)
            added: dict[str, list[MemoryVersion]] = {}
            for row in version_rows:
                version = self._version(row)
                added.setdefault(version.memory_id, []).append(version)

        buckets = base.versions_by_memory if base else {}
        snapshot = base.snapshot if base else MemorySnapshot()
        if added:
            buckets = buckets.copy()
            for mid, additions in added.items():
                versions = (*buckets.get(mid, ()), *additions)
                buckets[mid] = tuple(sorted(versions, key=lambda v: v.revision))
        if added or sources:
            versions = (tuple(v for mid in sorted(buckets) for v in buckets[mid])
                        if added else snapshot.versions)
            snapshot = MemorySnapshot(versions=versions, sources=snapshot.sources + sources)
        entry = _SnapshotCacheEntry(signature, buckets, snapshot)
        with self._cache_lock:
            # A slower transaction must not replace a concurrent reader's snapshot.
            if self._snapshot_cache.get(session_id) is cached:
                self._snapshot_cache[session_id] = entry
        return snapshot

    def commit(self, change_set: MemoryChangeSet) -> CommitResult:
        """Persist a complete change set on one connection and transaction."""
        with self._transaction() as connection:
            return self._commit_with_connection(connection, change_set)

    def _commit_with_connection(self, connection, change_set):
        memory_ids, version_ids = [], []
        source = connection.execute(
            "SELECT text FROM sources WHERE source_id=? AND session_id=?",
            (change_set.source_id, change_set.session_id),
        ).fetchone()
        if source is None:
            raise ValueError("source_must_be_saved_in_change_session")
        dependencies = ()
        if change_set.decision_source_id:
            saved = connection.execute("SELECT 1 FROM sources WHERE source_id=? AND session_id=?",
                                       (change_set.decision_source_id, change_set.session_id)).fetchone()
            if not saved:
                raise ValueError("decision_source_must_be_saved_in_change_session")
            dependencies = (change_set.decision_source_id,)
        # Upgrade old stores only on a write. BEGIN IMMEDIATE serializes
        # concurrent upgrades; a failed change rolls back the ALTER too.
        columns = {column["name"] for column in connection.execute("PRAGMA table_info(versions)")}
        if "source_quote_json" not in columns:
            connection.execute("ALTER TABLE versions ADD COLUMN source_quote_json TEXT")
        if "source_observation" not in columns:
            connection.execute("ALTER TABLE versions ADD COLUMN source_observation TEXT")
        if "target_version_id" not in columns:
            connection.execute("ALTER TABLE versions ADD COLUMN target_version_id TEXT")
        for change in change_set.changes:
            memory_id, version_id = self._apply_change(connection, change, source["text"], dependencies)
            memory_ids.append(memory_id)
            version_ids.append(version_id)
        result = CommitResult(change_set=change_set, memory_ids=tuple(memory_ids),
                              version_ids=tuple(version_ids))
        return result

    def _apply_change(self, connection, change: MemoryChange, source_text: str, dependencies=()) -> tuple[str, str]:
        proposal = change.proposal
        quote = proposal.evidence
        if quote.end > len(source_text) or source_text[quote.start:quote.end] != quote.text:
            raise ValueError("evidence_quote_does_not_match_source")
        observation = proposal.content.time.observed_at or proposal.content.time.observed_on
        observed = observation.isoformat() if observation is not None else None

        if change.kind == "add":
            memory_id = stable_id("memory", proposal.session_id, proposal.proposal_id)
            version_id = stable_id("version", memory_id, "1")
            source_ids = tuple(dict.fromkeys((proposal.source_id, *dependencies)))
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
        head = connection.execute(
            "SELECT version_id, revision FROM versions WHERE memory_id=? ORDER BY revision DESC LIMIT 1",
            (change.target_memory_id,),
        ).fetchone()
        if change.expected_version_id is not None and head["version_id"] != change.expected_version_id:
            raise ValueError("target_version_changed")
        target_id = change.target_version_id or row["current_version_id"]
        historical = target_id != row["current_version_id"]
        predecessor_sources = row["source_ids_json"]
        if historical:
            if change.kind != "correction" or change.expected_version_id is None:
                raise ValueError("historical_correction_requires_expected_version")
            segment = connection.execute(
                "SELECT source_ids_json FROM versions WHERE version_id=? AND memory_id=? AND kind!='withdraw'",
                (target_id, change.target_memory_id),
            ).fetchone()
            if segment is None:
                raise ValueError("target_version_not_found")
            revised = connection.execute(
                "SELECT 1 FROM versions WHERE memory_id=? AND kind IN ('merge','correction','withdraw') "
                "AND COALESCE(target_version_id,previous_version_id)=? LIMIT 1", (change.target_memory_id, target_id),
            ).fetchone()
            if revised:
                raise ValueError("target_segment_version_changed")
            predecessor_sources = segment["source_ids_json"]
        source_ids = tuple(dict.fromkeys((*json.loads(predecessor_sources), proposal.source_id, *dependencies)))
        if change.kind == "merge":
            content_json = row["content_json"]
            status = row["status"]
        elif change.kind == "withdraw":
            content_json = row["content_json"]
            status = "withdrawn"
        else:
            content_json = proposal.content.model_dump_json()
            status = "active"
        revision = head["revision"] + 1
        version_id = stable_id("version", change.target_memory_id, str(revision), proposal.proposal_id)
        connection.execute(
            "INSERT INTO versions(version_id, memory_id, revision, content_json, kind, recorded_at, "
            "source_ids_json, previous_version_id, source_quote_json, source_observation, target_version_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (version_id, change.target_memory_id, revision, content_json, change.kind,
             change.recorded_at.isoformat(), json.dumps(source_ids), head["version_id"], quote.model_dump_json(),
             observed, target_id),
        )
        if historical:
            return change.target_memory_id, version_id
        connection.execute(
            "UPDATE memories SET content_json=?, status=?, source_ids_json=?, current_version_id=?, recorded_at=? WHERE memory_id=?",
            (content_json, status, json.dumps(source_ids), version_id, change.recorded_at.isoformat(), change.target_memory_id),
        )
        return change.target_memory_id, version_id

    def now(self):
        return datetime.now(timezone.utc)
