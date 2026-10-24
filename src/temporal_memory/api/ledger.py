"""Small persistent run ledger. Every operation owns its SQLite connection."""
import json
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

from temporal_memory.api.contracts import now


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


TERMINAL = {"succeeded", "failed", "interrupted"}


class Ledger:
    def __init__(self, root):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "runs.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                    kind TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    request TEXT NOT NULL, status TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL,
                    UNIQUE(session_id, kind, key));
                CREATE TABLE IF NOT EXISTS events(run_id TEXT NOT NULL, seq INTEGER NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(run_id, seq));
            """)
        # A stopped process never silently replays potentially paid work.
        for run in self.list_runs():
            if run["status"] not in TERMINAL:
                self.finish(run["id"], "interrupted", {"error": {"category": "interrupted",
                    "code": "server_restarted", "partial_data_may_exist": True}})

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_session(self, title, mode):
        value = {"id": uuid4().hex, "title": title, "mode": mode, "created_at": now().isoformat(),
                 "protocol": "online-v1"}
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,?)", (value["id"], dump(value)))
        return value

    def session(self, sid):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise KeyError("session_not_found")
        return json.loads(row[0])

    def sessions(self):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM sessions ORDER BY rowid")]

    def reserve(self, sid, kind, key, request):
        fingerprint = sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM runs WHERE session_id=? AND kind=? AND key=?",
                                  (sid, kind, key)).fetchone()
            if previous is not None:
                if previous["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_key_conflict")
                return previous["id"], False
            rid = uuid4().hex
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,NULL,?)",
                       (rid, sid, kind, key, fingerprint, dump(request), "queued", now().isoformat()))
            self._event(db, rid, "run", "queued", {})
        return rid, True

    @staticmethod
    def _event(db, rid, stage, status, artifact):
        seq = db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE run_id=?", (rid,)).fetchone()[0]
        event = {"run_id": rid, "seq": seq, "occurred_at": now().isoformat(), "stage": stage,
                 "status": status, "artifact": artifact, "protocol": "online-events-v1"}
        db.execute("INSERT INTO events VALUES (?,?,?)", (rid, seq, dump(event)))
        return event

    def event(self, rid, stage, status, artifact=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._event(db, rid, stage, status, artifact or {})

    def start(self, rid):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE runs SET status='running' WHERE id=?", (rid,))
            self._event(db, rid, "run", "running", {})

    def finish(self, rid, status, result):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE runs SET status=?,result=? WHERE id=?", (status, dump(result), rid))
            self._event(db, rid, "run", status, result)

    def events(self, rid, after=0):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM events WHERE run_id=? AND seq>? ORDER BY seq", (rid, after))]

    @staticmethod
    def _run(row):
        value = dict(row)
        value.pop("fingerprint")
        value["request"] = json.loads(value["request"])
        value["result"] = json.loads(value["result"]) if value["result"] else None
        return value

    def run(self, rid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
        if row is None:
            raise KeyError("run_not_found")
        return self._run(row)

    def list_runs(self, sid=None):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM runs ORDER BY rowid" if sid is None else
                              "SELECT * FROM runs WHERE session_id=? ORDER BY rowid", () if sid is None else (sid,))
            return [self._run(row) for row in rows]
