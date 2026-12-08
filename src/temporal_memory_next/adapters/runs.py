"""SQLite run journal. No memory decisions, model calls or implicit re-execution."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from temporal_memory_next.application.contracts import OperationError, RunEvent
from temporal_memory_next.application.runs import RequestConflict, RunRecord


class SQLiteRunStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sessions(session_id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS runs(
                    run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, kind TEXT NOT NULL,
                    request_key TEXT, request_json TEXT NOT NULL, state TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, result_json TEXT, error TEXT,
                    UNIQUE(session_id, kind, request_key)
                );
                CREATE TABLE IF NOT EXISTS events(
                    run_id TEXT NOT NULL REFERENCES runs(run_id), sequence INTEGER NOT NULL,
                    event_json TEXT NOT NULL, PRIMARY KEY(run_id, sequence)
                );
            """)

    def acquire_owner(self):
        """One execution owner per journal; OS releases the lock after a crash."""
        handle = self.path.with_suffix(self.path.suffix + ".lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if self.path.with_suffix(self.path.suffix + ".lock").stat().st_size == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RuntimeError("run_journal_already_owned") from exc
        return handle

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _transaction(self):
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn

    @staticmethod
    def _record(row):
        protocol = json.loads(row["request_json"]).get("run_protocol", "next-runs-v1")
        error = row["error"]
        if error is not None and protocol in ("next-runs-v2", "next-runs-v3"):
            error = OperationError.model_validate_json(error)
        return RunRecord(
            **{key: row[key] for key in ("run_id", "session_id", "kind", "state", "request_json")},
            run_protocol=protocol, error=error,
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            result=json.loads(row["result_json"]) if row["result_json"] else None,
        )

    def create_session(self, session_id):
        with self._transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO sessions VALUES(?)", (session_id,))

    def sessions(self):
        with closing(self._connect()) as conn:
            return tuple(row[0] for row in conn.execute("SELECT session_id FROM sessions ORDER BY session_id"))

    def has_session(self, session_id):
        with closing(self._connect()) as conn:
            return conn.execute("SELECT 1 FROM sessions WHERE session_id=?", (session_id,)).fetchone() is not None

    def claim(self, session_id, kind, request_json, key):
        with self._transaction() as conn:
            if key is not None:
                previous = conn.execute("SELECT * FROM runs WHERE session_id=? AND kind=? AND request_key=?",
                                        (session_id, kind, key)).fetchone()
                if previous:
                    if previous["request_json"] != request_json:
                        raise RequestConflict("request_key_payload_mismatch")
                    return self._record(previous), False
            now = datetime.now(timezone.utc).isoformat()
            run_id = f"run-{uuid4().hex}"
            conn.execute("INSERT OR IGNORE INTO sessions VALUES(?)", (session_id,))
            conn.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (run_id, session_id, kind, key, request_json, "queued", now, now, None, None))
            if key is None and json.loads(request_json).get("run_protocol") in ("next-runs-v2", "next-runs-v3"):
                conn.execute("""CREATE TABLE IF NOT EXISTS prunable_runs(
                    run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE)""")
                conn.execute("INSERT INTO prunable_runs VALUES(?)", (run_id,))
            return self._record(conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()), True

    @staticmethod
    def _append(conn, run_id, stage, status, *, artifact_ids=(), error=None, step_id=None, proposal_id=None):
        sequence = conn.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM events WHERE run_id=?", (run_id,)).fetchone()[0]
        event = RunEvent(run_id=run_id, sequence=sequence, stage=stage, status=status,
                         occurred_at=datetime.now(timezone.utc), artifact_ids=tuple(artifact_ids), error=error,
                         step_id=step_id, proposal_id=proposal_id)
        conn.execute("INSERT INTO events VALUES(?,?,?)", (run_id, sequence, event.model_dump_json()))
        return event

    def emit(self, run_id, stage, status, *, artifact_ids=(), error=None, step_id=None, proposal_id=None):
        with self._transaction() as conn:
            return self._append(conn, run_id, stage, status, artifact_ids=artifact_ids, error=error,
                                step_id=step_id, proposal_id=proposal_id)

    def start(self, run_id):
        with self._transaction() as conn:
            changed = conn.execute("UPDATE runs SET state='running', updated_at=? WHERE run_id=? AND state='queued'",
                                   (datetime.now(timezone.utc).isoformat(), run_id)).rowcount
            if not changed:
                return False
            self._append(conn, run_id, "run", "started")
            return True

    def cancel_queued(self, run_id):
        with self._transaction() as conn:
            row = conn.execute("SELECT state,request_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if row["state"] == "cancelled":
                return
            if row["state"] != "queued" or json.loads(row["request_json"]).get("run_protocol") not in (
                    "next-runs-v2", "next-runs-v3"):
                raise RequestConflict("run_not_queued")
            conn.execute("UPDATE runs SET state='cancelled', updated_at=? WHERE run_id=?",
                         (datetime.now(timezone.utc).isoformat(), run_id))
            self._append(conn, run_id, "cancel", "completed", step_id=f"{run_id}-cancel")

    def prune(self, session_id: str, *, before: datetime, apply: bool = False) -> tuple[str, ...]:
        """Keep keyed receipts, archived rows and active work. Only an offline owner may apply."""
        if before.utcoffset() is None or before > datetime.now(timezone.utc):
            raise ValueError("retention_cutoff_must_be_an_elapsed_aware_instant")
        owner = self.acquire_owner() if apply else None
        try:
            with self._transaction() as conn:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prunable_runs'").fetchone():
                    return ()
                rows = conn.execute("""
                    SELECT r.run_id FROM runs r JOIN prunable_runs p ON p.run_id=r.run_id
                    WHERE r.session_id=? AND r.request_key IS NULL AND r.updated_at < ?
                      AND r.state IN ('completed','failed','interrupted','cancelled')
                    ORDER BY r.updated_at, r.run_id""",
                    (session_id, before.astimezone(timezone.utc).isoformat())).fetchall()
                ids = tuple(row["run_id"] for row in rows)
                if apply:
                    conn.executemany("DELETE FROM events WHERE run_id=?", [(rid,) for rid in ids])
                    conn.executemany("DELETE FROM runs WHERE run_id=?", [(rid,) for rid in ids])
                return ids
        finally:
            if owner is not None:
                owner.close()

    def finish(self, run_id, *, result=None, error=None):
        state = "failed" if error is not None else "completed"
        with self._transaction() as conn:
            changed = conn.execute(
                "UPDATE runs SET state=?, result_json=?, error=?, updated_at=? WHERE run_id=? AND state='running'",
                (state, json.dumps(result, ensure_ascii=False) if result is not None else None,
                 error.model_dump_json() if isinstance(error, OperationError) else error,
                 datetime.now(timezone.utc).isoformat(), run_id)).rowcount
            if not changed:
                raise RequestConflict("run_not_running")
            self._append(conn, run_id, "run", state, error=error)

    def recover(self):
        with self._transaction() as conn:
            rows = conn.execute("SELECT run_id,request_json FROM runs WHERE state IN ('queued','running')").fetchall()
            for row in rows:
                if json.loads(row["request_json"]).get("run_protocol") not in ("next-runs-v2", "next-runs-v3"):
                    continue
                error = OperationError(code="execution_interrupted", stage="run",
                                       message="Execution stopped before a terminal result was recorded.")
                conn.execute("UPDATE runs SET state='interrupted', error=?, updated_at=? WHERE run_id=?",
                             (error.model_dump_json(), datetime.now(timezone.utc).isoformat(), row["run_id"]))
                self._append(conn, row["run_id"], "run", "failed", error=error)

    def snapshot(self, run_id, after=0):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            events = conn.execute("SELECT event_json FROM events WHERE run_id=? AND sequence>? ORDER BY sequence",
                                  (run_id, after)).fetchall()
        result = []
        for item in events:
            payload = json.loads(item[0])
            payload.setdefault("event_protocol", "next-events-v1")
            result.append(RunEvent.model_validate_json(json.dumps(payload)))
        return self._record(row), tuple(result)
