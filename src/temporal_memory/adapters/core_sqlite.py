"""Independent append-only SQLite repository. Never opens a legacy schema."""
from datetime import datetime, timezone
from hashlib import sha256
import sqlite3

from temporal_memory.core.application import CommitBatch, MemorySnapshot
from temporal_memory.core.domain import Assertion, Entity, Relation, MemoryVersion, SourceMessage, validate_quote
from temporal_memory.core.ports import ConcurrentWriteError, IdempotencyConflict, ModelCallRecord


def utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class SQLiteRepository:
    def __init__(self, path=":memory:", *, clock=lambda: datetime.now(timezone.utc)):
        self.clock = clock
        self.db = sqlite3.connect(path, isolation_level=None)
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables and "core_meta" not in tables:
            self.db.close()
            raise ValueError("not_a_workbench_v2_database")
        if tables and self.db.execute("SELECT version FROM core_meta").fetchone() != (1,):
            self.db.close()
            raise ValueError("unsupported_core_schema")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS core_meta(version INTEGER NOT NULL);
            INSERT INTO core_meta SELECT 1 WHERE NOT EXISTS(SELECT 1 FROM core_meta);
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, session TEXT NOT NULL,
                known_at TEXT NOT NULL, stored_at TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS records(kind TEXT NOT NULL, session TEXT NOT NULL,
                id TEXT NOT NULL, known_at TEXT NOT NULL, stored_at TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(kind,session,id,known_at));
            CREATE TABLE IF NOT EXISTS commits(session TEXT NOT NULL, key TEXT NOT NULL,
                sequence INTEGER NOT NULL, recorded_at TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(session,key), UNIQUE(session,sequence));
            CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, source_id TEXT NOT NULL, payload TEXT NOT NULL);
        """)
        for table in ("sources", "records", "commits", "calls"):
            for operation in ("UPDATE", "DELETE"):
                self.db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation} BEFORE {operation} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'core records are append-only'); END")

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def get_source(self, source_id):
        row = self.db.execute("SELECT payload FROM sources WHERE id=?", (source_id,)).fetchone()
        return SourceMessage.model_validate_json(row[0]) if row else None

    def save_source(self, source):
        payload = source.model_dump_json()
        old = self.get_source(source.source_id)
        if old is not None:
            if old != source:
                raise IdempotencyConflict("source_id_reused")
            return
        stamp = self.clock()
        if source.known_at > stamp:
            raise ValueError("future_source")
        self.db.execute("INSERT INTO sources VALUES(?,?,?,?,?)", (
            source.source_id, source.session_id, utc(source.known_at), utc(stamp), payload))

    def save_call(self, source_id, call):
        if self.get_source(source_id) is None:
            raise ValueError("call_source_missing")
        self.db.execute("INSERT INTO calls VALUES(?,?,?)", (call.call_id, source_id, call.model_dump_json()))

    def calls(self, source_id):
        return tuple(ModelCallRecord.model_validate_json(r[0]) for r in self.db.execute(
            "SELECT payload FROM calls WHERE source_id=? ORDER BY rowid", (source_id,)))

    def committed(self, session_id, idempotency_key):
        row = self.db.execute("SELECT payload FROM commits WHERE session=? AND key=?", (session_id, idempotency_key)).fetchone()
        return CommitBatch.model_validate_json(row[0]) if row else None

    def _snapshot(self, session_id, known_as_of):
        cutoff = utc(known_as_of)
        sources = tuple(SourceMessage.model_validate_json(r[0]) for r in self.db.execute(
            "SELECT payload FROM sources WHERE session=? AND known_at<=? AND stored_at<=? ORDER BY rowid",
            (session_id, cutoff, cutoff)))
        kinds = {"entity": (Entity, {}), "relation": (Relation, {}), "assertion": (Assertion, {}), "version": (MemoryVersion, {})}
        for kind, identity, payload in self.db.execute(
                "SELECT kind,id,payload FROM records WHERE session=? AND known_at<=? AND stored_at<=? ORDER BY known_at,rowid",
                (session_id, cutoff, cutoff)):
            model, values = kinds[kind]
            values[identity] = model.model_validate_json(payload)
        sequence = self.db.execute("SELECT COALESCE(MAX(sequence),0) FROM commits WHERE session=? AND recorded_at<=?",
                                   (session_id, cutoff)).fetchone()[0]
        return MemorySnapshot(session_id=session_id, known_as_of=known_as_of, sequence=sequence, sources=sources,
            entities=tuple(kinds['entity'][1].values()), relations=tuple(kinds['relation'][1].values()),
            assertions=tuple(kinds['assertion'][1].values()), versions=tuple(kinds['version'][1].values()))

    def snapshot(self, session_id, known_as_of):
        self.db.execute("BEGIN")
        try:
            return self._snapshot(session_id, known_as_of)
        finally:
            self.db.rollback()

    def commit(self, batch):
        batch = CommitBatch.model_validate_json(batch.model_dump_json())
        payload = batch.model_dump_json()
        digest = sha256(payload.encode()).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.db.execute("SELECT digest,sequence FROM commits WHERE session=? AND key=?",
                                  (batch.session_id, batch.idempotency_key)).fetchone()
            if old:
                if old[0] != digest:
                    raise IdempotencyConflict("commit_key_reused")
                self.db.rollback()
                return old[1]
            stamp = self.clock()
            snapshot = self._snapshot(batch.session_id, stamp)
            if snapshot.sequence != batch.expected_sequence:
                raise ConcurrentWriteError("stale_snapshot")
            self._validate(batch, snapshot, stamp)
            for kind, items in (("entity", batch.entities), ("relation", batch.relations),
                                ("assertion", batch.assertions), ("version", batch.versions)):
                for item in items:
                    identity = getattr(item, kind + "_id")
                    when = item.recorded_at if kind == "version" else item.known_at
                    self.db.execute("INSERT INTO records VALUES(?,?,?,?,?,?)", (
                        kind, batch.session_id, identity, utc(when), utc(stamp), item.model_dump_json()))
            sequence = snapshot.sequence + 1
            self.db.execute("INSERT INTO commits VALUES(?,?,?,?,?,?)", (
                batch.session_id, batch.idempotency_key, sequence, utc(stamp), digest, payload))
            self.db.commit()
            return sequence
        except BaseException:
            self.db.rollback()
            raise

    def _validate(self, batch, snapshot, stamp):
        groups = (("entity_id", snapshot.entities, batch.entities), ("relation_id", snapshot.relations, batch.relations),
                  ("assertion_id", snapshot.assertions, batch.assertions), ("version_id", snapshot.versions, batch.versions))
        for field, old, new in groups:
            ids = [getattr(x, field) for x in new]
            if len(set(ids)) != len(ids) or set(ids) & {getattr(x, field) for x in old}:
                raise ValueError("record_id_already_exists")
            if any((x.recorded_at if isinstance(x, MemoryVersion) else x.known_at) > stamp for x in new):
                raise ValueError("future_record")
        entities = {e.entity_id for e in (*snapshot.entities, *batch.entities)}
        relations = {r.relation_id for r in (*snapshot.relations, *batch.relations)}
        assertions = {a.assertion_id: a for a in (*snapshot.assertions, *batch.assertions)}
        for a in batch.assertions:
            source = self.get_source(a.evidence.source_id)
            if source is None or source.session_id != a.session_id or source.known_at > a.known_at:
                raise ValueError("invalid_assertion_source")
            validate_quote(a.evidence, source)
            if a.subject_id not in entities or a.relation_id not in relations:
                raise ValueError("missing_assertion_reference")
            if a.object.kind == "entity" and a.object.entity_id not in entities:
                raise ValueError("missing_object_entity")
        latest = {}
        for v in sorted(snapshot.versions, key=lambda v: v.revision):
            latest[v.memory_id] = v
        for version in batch.versions:
            old = latest.get(version.memory_id)
            if old is None and version.revision != 1:
                raise ValueError("missing_predecessor")
            if old and (version.previous_version_id != old.version_id or version.revision != old.revision + 1
                        or not set(old.assertion_ids) <= set(version.assertion_ids)):
                raise ValueError("invalid_revision_chain")
            if any(aid not in assertions or assertions[aid].known_at > version.recorded_at for aid in version.assertion_ids):
                raise ValueError("invalid_version_evidence")
            if old and version.recorded_at < old.recorded_at:
                raise ValueError("backdated_revision")
            latest[version.memory_id] = version
