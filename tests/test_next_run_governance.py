"""Durable queue cancellation and explicit, scoped offline retention."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.adapters.runs import SQLiteRunStore
from temporal_memory_next.api import create_app
from temporal_memory_next.application.runs import QueryCommand, WriteCommand
from temporal_memory_next.bootstrap import build_runtime
from temporal_memory_next.semantic.mock import MockSemanticAdapter


pytestmark = pytest.mark.next


class Gate(MockSemanticAdapter):
    def __init__(self):
        self.started, self.release = Event(), Event()
        self.sources = []

    def extract(self, source):
        self.sources.append(source.source_id)
        if source.source_id == "busy":
            self.started.set()
            if not self.release.wait(timeout=10):
                raise TimeoutError("test_gate")
        return super().extract(source)


def test_queue_cancel_is_durable_idempotent_and_sse_closes_before_execution(tmp_path):
    path = tmp_path / "memory.sqlite3"
    semantic = Gate()
    base = "/api/rebuild/runs/"
    messages = "/api/rebuild/sessions/test/messages"
    busy, queued = ({"source_id": key, "text": "我喜欢茶。"} for key in ("busy", "queued"))
    with TestClient(create_app(path, semantic=semantic)) as api:
        active = api.post(messages + "?wait=false", json=busy).json()
        assert semantic.started.wait(3)
        try:
            assert api.post(base + active["run_id"] + "/cancel").status_code == 409
            pending = api.post(messages + "?wait=false", json=queued)
            assert pending.status_code == 202 and pending.json()["run_state"] == "queued"
            rid = pending.json()["run_id"]
            cancel = api.post(base + rid + "/cancel")
            assert cancel.status_code == 200
            receipt = cancel.json()
            assert receipt["run_state"] == "cancelled" and receipt["result"] is None and receipt["error"] is None
            assert [(e["stage"], e["status"]) for e in receipt["events"]] == [("cancel", "completed")]
            assert api.post(base + rid + "/cancel").json() == receipt
            assert api.post(messages, json=queued).json() == receipt
            stream = api.get(base + rid + "/events")
            assert stream.status_code == 200 and stream.text.count("data: ") == 1
            assert api.get(base + rid + "/events", headers={"Last-Event-ID": "1"}).text == ""
            assert api.get(base + rid + "/observations").json()["run_state"] == "cancelled"
        finally:
            semantic.release.set()
        assert api.post(messages, json=busy).json()["run_state"] == "completed"
        assert api.post(base + active["run_id"] + "/cancel").status_code == 409
    with TestClient(create_app(path)) as reopened:
        assert reopened.post(messages, json=queued).json() == reopened.get(base + rid).json() == receipt
        assert reopened.post(base + "absent/cancel").status_code == 404
        assert reopened.get("/api/rebuild/sessions/test/sources/queued").status_code == 404
    assert semantic.sources == ["busy"]


def test_waiting_submit_returns_cancelled_receipt_before_active_operation_finishes(tmp_path):
    gate = Gate()
    backend = build_runtime(tmp_path / "memory.sqlite3", semantic=gate)
    runner = backend["runs"]
    try:
        runner.submit("s", WriteCommand("我喜欢茶", source_id="busy"), wait=False)
        assert gate.started.wait(2)
        command = WriteCommand("我喜欢水", source_id="extra")
        queued, _ = runner.submit("s", command, wait=False)
        with ThreadPoolExecutor(1) as pool:
            waiter = pool.submit(runner.submit, "s", command, wait=True)
            record, events = runner.cancel(queued.run_id)
            assert waiter.result(timeout=2) == (record, events) and record.state == "cancelled"
    finally:
        gate.release.set()
        runner.close()


def test_prune_only_new_unkeyed_terminal_runs_and_keep_exact_keyed_receipts(tmp_path):
    path = tmp_path / "memory.sqlite3"
    backend = build_runtime(path)
    store, runner = backend["journal"], backend["runs"]
    cutoff = lambda: datetime.now(timezone.utc)
    command = QueryCommand("我喜欢什么")
    try:
        clean, _ = runner.submit("demo", command)
        keyed, keyed_events = runner.submit("demo", command, key="remember-this")
        other, _ = runner.submit("other", command)
        old, _ = runner.submit("demo", command)
        # Simulate a pre-retention journal entry with a valid v2 result and no opt-in marker.
        with sqlite3.connect(store.path) as conn:
            conn.execute("DELETE FROM prunable_runs WHERE run_id=?", (old.run_id,))
        active, _ = store.claim("demo", "query", '{"run_protocol":"next-runs-v2"}', None)
        assert store.start(active.run_id)
        pending, _ = store.claim("demo", "query", '{"run_protocol":"next-runs-v2"}', None)
        assert store.prune("demo", before=cutoff()) == (clean.run_id,)
        assert store.prune("demo", before=cutoff() - timedelta(days=1)) == ()
        with pytest.raises(RuntimeError, match="already_owned"):
            store.prune("demo", before=cutoff(), apply=True)
    finally:
        runner.close()
    with pytest.raises(ValueError, match="elapsed_aware"):
        store.prune("demo", before=datetime.now())
    cli = Path(__file__).resolve().parents[1] / "scripts/prune_next_runs.py"
    cmd = [sys.executable, "-X", "utf8", str(cli), "--data-dir", str(tmp_path), "--session", "demo",
           "--before", cutoff().isoformat()]
    for extra, expected in (([], "preview"), (["--apply"], "applied")):
        reply = subprocess.run(cmd + extra, capture_output=True, check=True)
        assert json.loads(reply.stdout) == {"mode": expected, "count": 1, "run_ids": [clean.run_id]}
    assert store.snapshot(active.run_id)[0].state == "running"
    assert store.snapshot(pending.run_id)[0].state == "queued"
    assert store.snapshot(old.run_id)[0].state == store.snapshot(other.run_id)[0].state == "completed"
    with pytest.raises(KeyError):
        store.snapshot(clean.run_id)
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE run_id=?", (clean.run_id,)).fetchone()[0] == 0
    reopened = build_runtime(path)
    try:
        assert reopened["runs"].submit("demo", command, key="remember-this") == (keyed, keyed_events)
        assert reopened["runs"].snapshot(active.run_id)[0].state == "interrupted"
        assert reopened["runs"].snapshot(pending.run_id)[0].state == "interrupted"
    finally:
        reopened["runs"].close()


def test_reading_or_previewing_pre_governance_journal_preserves_its_bytes(tmp_path):
    path = tmp_path / "archived.runs.sqlite3"
    journal = SQLiteRunStore(path)
    saved, _ = journal.claim("archive", "query", '{"run_protocol":"next-runs-v1"}', None)
    before = path.read_bytes()
    reopened = SQLiteRunStore(path)
    assert reopened.snapshot(saved.run_id)[0] == saved
    assert reopened.prune("archive", before=datetime.now(timezone.utc)) == ()
    assert path.read_bytes() == before
