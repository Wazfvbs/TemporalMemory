"""A committed version retains the exact source span that caused the change."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import sqlite3
from threading import Barrier, Event

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.memory.models import (
    MemoryChange, MemoryChangeSet, MemoryContent, MemoryProposal, SourceMessage, SourceQuote,
)
from temporal_memory_next.temporal.models import TimeAnnotation


AT = datetime(2026, 11, 25, tzinfo=timezone.utc)
OLD = "2026-09-10"
NEW = "2026-10-15"


def make_change(store, source_id, text, quoted, value, kind="add", target=None, *, time=None):
    src = SourceMessage(source_id=source_id, session_id="s", text=text, known_at=AT, message_at=AT)
    store.save_source(src)
    offset = text.index(quoted)
    evidence = SourceQuote(source_id=source_id, start=offset, end=offset + len(quoted), text=quoted)
    proposal = MemoryProposal(
        proposal_id=source_id + "-p", source_id=source_id, session_id="s", raw_text=text, evidence=evidence,
        content=MemoryContent(subject="星河-01", relation="截止日", object=value, time=time or TimeAnnotation()),
    )
    return MemoryChange(kind=kind, session_id="s", recorded_at=AT, reason="fixture",
                        target_memory_id=target, proposal=proposal)


def commit(store, *changes):
    return store.commit(MemoryChangeSet(session_id="s", source_id=changes[0].proposal.source_id, changes=changes))


def test_each_version_keeps_its_own_span_after_reopen(tmp_path):
    store = SQLiteStore(tmp_path / "quotes.db")
    first = make_change(store, "one", f"🗓 星河-01 的截止日是 {OLD}。", OLD, OLD)
    memory_id, = commit(store, first).memory_ids
    correction = make_change(store, "two", f"更正：{OLD} 有误，截止日应为 {NEW}。", f"截止日应为 {NEW}", NEW,
                             "correction", memory_id)
    confirmation = make_change(store, "three", f"已复核，仍是 {NEW}。", NEW, NEW, "merge", memory_id)
    withdrawal = make_change(store, "four", "撤回此前的截止日，等待重新排期。", "撤回此前的截止日", NEW,
                             "withdraw", memory_id)
    for item in (correction, confirmation, withdrawal):
        commit(store, item)

    reopened = SQLiteStore(store.path)
    versions = reopened.versions(memory_id)
    assert versions == reopened.read_snapshot("s").versions
    assert [v.source_quote for v in versions] == [
        c.proposal.evidence for c in (first, correction, confirmation, withdrawal)
    ]
    assert versions[-1].source_ids == ("one", "two", "three", "four")
    for version in versions:
        span = version.source_quote
        assert reopened.source(span.source_id).text[span.start:span.end] == span.text
        assert version.source_observation is None


def test_two_observations_in_one_source_keep_each_claims_precision_and_time(tmp_path):
    store = SQLiteStore(tmp_path / "observations.db")
    day = date(2026, 8, 3)
    instant = datetime.fromisoformat("2026-08-09T13:05:01+08:00")
    first_clause = f"{day} 确认截止日为 {NEW}"
    second_clause = f"{instant.isoformat()} 再次确认截止日仍为 {NEW}"
    text = f"{first_clause}；{second_clause}。"
    first = make_change(store, "shared", text, first_clause, NEW, time=TimeAnnotation(observed_on=day))
    memory_id, = commit(store, first).memory_ids
    again = make_change(store, "shared", text, second_clause, NEW, "merge", memory_id,
                        time=TimeAnnotation(observed_at=instant))
    commit(store, again)
    initial, repeated = SQLiteStore(store.path).read_snapshot("s").versions
    assert initial.source_observation == day
    assert repeated.source_observation.isoformat() == instant.isoformat()
    assert initial.source_ids == repeated.source_ids == ("shared",)
    assert [v.source_quote.text for v in (initial, repeated)] == [first_clause, second_clause]
    assert repeated.content.time == initial.content.time


def pre_m3_store(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("""CREATE TABLE versions (
            version_id TEXT PRIMARY KEY, memory_id TEXT NOT NULL REFERENCES memories(memory_id),
            revision INTEGER NOT NULL, content_json TEXT NOT NULL, kind TEXT NOT NULL, recorded_at TEXT NOT NULL,
            source_ids_json TEXT NOT NULL, previous_version_id TEXT)""")
    store = SQLiteStore(path)
    old = make_change(store, "old", f"截止日为 {OLD}。", OLD, OLD)
    content = old.proposal.content.model_dump_json()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?)",
                     ("old-m", "s", content, "active", '["old"]', "old-v", AT.isoformat()))
        conn.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)",
                     ("old-v", "old-m", 1, content, "add", AT.isoformat(), '["old"]', None))
    return store


@pytest.mark.parametrize("already_has_quote_column", [False, True])
def test_reading_earlier_database_leaves_file_identical_and_span_unknown(tmp_path, already_has_quote_column):
    store = pre_m3_store(tmp_path / "pre-m3.db")
    if already_has_quote_column:
        with closing(sqlite3.connect(store.path)) as conn, conn:
            conn.execute("ALTER TABLE versions ADD COLUMN source_quote_json TEXT")
    before = sha256(store.path.read_bytes()).digest()
    with closing(sqlite3.connect(store.path)) as conn:
        schema = conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        default_sync = conn.execute("PRAGMA synchronous").fetchone()[0]
        assert "idx_versions_memory_revision" not in dict(schema)
    reopened = SQLiteStore(store.path)
    historical, = reopened.versions("old-m")
    assert historical == reopened.read_snapshot("s").versions[0]
    assert historical.source_ids == ("old",) and historical.source_quote is None
    assert historical.source_observation is None
    assert sha256(store.path.read_bytes()).digest() == before
    with closing(sqlite3.connect(store.path)) as conn:
        assert conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == schema
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    with reopened._transaction() as conn:
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == default_sync

    correct = make_change(store, "new", f"更正到 {NEW}。", NEW, NEW, "correction", "old-m")
    commit(store, correct)
    previous, current = SQLiteStore(store.path).versions("old-m")
    assert previous == historical
    assert current.previous_version_id == previous.version_id
    assert current.source_ids == ("old", "new") and current.source_quote == correct.proposal.evidence


def test_failed_upgrade_and_partial_batch_roll_back_together(tmp_path):
    store = pre_m3_store(tmp_path / "rollback.db")
    change = make_change(store, "new", f"更正为 {NEW}。", NEW, NEW, "correction", "old-m")
    bad_quote = change.proposal.evidence.model_copy(update={"text": "失配"})
    invalid = change.model_copy(update={"proposal": change.proposal.model_copy(update={"evidence": bad_quote})})
    with pytest.raises(ValueError, match="evidence_quote_does_not_match_source"):
        commit(store, change, invalid)
    with closing(sqlite3.connect(store.path)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(versions)")}
        assert columns.isdisjoint({"source_quote_json", "source_observation"})
    assert len(store.versions("old-m")) == 1
    assert store.source("new").text == change.proposal.raw_text


def test_concurrent_first_commits_upgrade_previous_schema_once(tmp_path):
    store = pre_m3_store(tmp_path / "concurrent.db")
    barrier = Barrier(2)

    def write(i):
        conn = SQLiteStore(store.path)
        change = make_change(conn, f"new-{i}", f"新日期 {NEW}。", NEW, NEW)
        barrier.wait(timeout=10)
        return commit(conn, change).memory_ids[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(write, range(2)))
    assert len(set(ids)) == 2
    assert [store.versions(mid)[0].source_quote.source_id for mid in ids] == ["new-0", "new-1"]


def test_concurrent_decisions_from_same_version_commit_only_once(tmp_path):
    store = SQLiteStore(tmp_path / "race.db")
    first = make_change(store, "initial", f"截止日为 {NEW}。", NEW, NEW)
    result = commit(store, first)
    memory_id, = result.memory_ids
    version_id, = result.version_ids
    merge = make_change(store, "confirm", f"确认 {NEW}。", NEW, NEW, "merge", memory_id)
    merge = merge.model_copy(update={"expected_version_id": version_id})
    barrier = Barrier(2)

    def write(_):
        other = SQLiteStore(store.path)
        barrier.wait(timeout=10)
        try:
            commit(other, merge)
            return "committed"
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write, range(2))) == ["committed", "target_version_changed"]
    initial, confirmation = store.versions(memory_id)
    assert confirmation.previous_version_id == initial.version_id
    assert confirmation.source_ids == ("initial", "confirm")


def test_stale_merge_rolls_back_other_changes_in_same_batch(tmp_path):
    store = SQLiteStore(tmp_path / "stale-batch.db")
    first = make_change(store, "initial", f"截止日为 {NEW}。", NEW, NEW)
    original = commit(store, first)
    memory_id, = original.memory_ids
    confirmed = make_change(store, "confirm", f"再次确认 {NEW}。", NEW, NEW, "merge", memory_id)
    commit(store, confirmed)
    unrelated = make_change(store, "next", f"记下日期 {NEW}。", NEW, NEW)
    stale = unrelated.model_copy(update={
        "kind": "merge", "target_memory_id": memory_id, "expected_version_id": original.version_ids[0],
    })
    before = store.read_snapshot("s")
    with pytest.raises(ValueError, match="target_version_changed"):
        commit(store, unrelated, stale)
    assert store.read_snapshot("s") is before


@pytest.mark.parametrize("empty_file", [False, True])
def test_new_store_enables_wal_and_revision_index(tmp_path, empty_file):
    path = tmp_path / "new.db"
    if empty_file:
        path.touch()
    store = SQLiteStore(path)
    with closing(store._connect()) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        columns = conn.execute("PRAGMA index_info(idx_versions_memory_revision)").fetchall()
        assert [column["name"] for column in columns] == ["memory_id", "revision"]
    for writer in (store, SQLiteStore(path)):
        with writer._transaction() as conn:
            assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1


def test_concurrent_first_opens_share_one_wal_database(tmp_path):
    path = tmp_path / "concurrent-init.db"
    barrier = Barrier(10)

    def open_store(i):
        barrier.wait(timeout=10)
        store = SQLiteStore(path)
        return commit(store, make_change(store, str(i), NEW, NEW, NEW)).memory_ids[0]

    with ThreadPoolExecutor(max_workers=10) as pool:
        memory_ids = set(pool.map(open_store, range(10)))
    store = SQLiteStore(path)
    with closing(store._connect()) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert len(memory_ids) == 10
    assert {version.memory_id for version in store.read_snapshot("s").versions} == memory_ids


def track_version_reads(store, monkeypatch):
    decoded = []

    def count_version(row):
        decoded.append(row["version_id"])
        return SQLiteStore._version(row)

    monkeypatch.setattr(store, "_version", count_version)
    return decoded


def test_incremental_snapshot_reuses_rows_and_matches_cold_reads_across_writers(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / "snapshot.db")
    other = SQLiteStore(store.path)
    first = make_change(store, "z", OLD, OLD, OLD)
    memory_id, = commit(store, first).memory_ids
    another = make_change(other, "a", NEW, NEW, NEW)
    commit(other, another)
    decoded = track_version_reads(store, monkeypatch)

    snapshot = store.read_snapshot("s")
    assert len(decoded) == 2
    assert [s.source_id for s in snapshot.sources] == ["z", "a"]
    assert store.read_snapshot("s") is snapshot
    assert len(decoded) == 2

    for index, kind in enumerate(("merge", "correction", "state_change", "withdraw")):
        decoded.clear()
        writer = (store, other)[index % 2]
        change = make_change(writer, kind, NEW, NEW, NEW, kind, memory_id)
        source_only = store.read_snapshot("s")
        assert source_only.versions == snapshot.versions
        assert source_only.sources[-1].source_id == kind
        assert source_only.sources[0] is snapshot.sources[0]
        assert decoded == []
        result = commit(writer, change)
        snapshot = store.read_snapshot("s")
        assert decoded == list(result.version_ids)
        assert snapshot == SQLiteStore(store.path).read_snapshot("s")
        order = [(v.memory_id, v.revision) for v in snapshot.versions]
        assert order == sorted(order)
        assert store.read_snapshot("s") is snapshot
        assert decoded == list(result.version_ids)

    other.save_source(snapshot.sources[0].model_copy(update={"source_id": "outside", "session_id": "another"}))
    assert store.read_snapshot("s") == snapshot
    assert [s.source_id for s in store.read_snapshot("another").sources] == ["outside"]
    assert decoded == list(result.version_ids)


@pytest.mark.parametrize("table", ["sources", "versions"])
def test_snapshot_reloads_when_external_deletion_reduces_row_count(tmp_path, monkeypatch, table):
    store = SQLiteStore(tmp_path / "delete.db")
    for sid in ("a", "b", "c"):
        commit(store, make_change(store, sid, NEW, NEW, NEW))
    before = store.read_snapshot("s")
    with closing(sqlite3.connect(store.path)) as conn, conn:
        # Leave the maximum rowid unchanged. The count must invalidate the cache.
        conn.execute(f"DELETE FROM {table} WHERE rowid=2")
    decoded = track_version_reads(store, monkeypatch)
    after = store.read_snapshot("s")
    assert after != before and after == SQLiteStore(store.path).read_snapshot("s")
    assert decoded == [v.version_id for v in after.versions]


def test_slow_snapshot_reader_cannot_overwrite_a_newer_committed_view(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / "concurrent-reads.db")
    other = SQLiteStore(store.path)
    commit(store, make_change(store, "a", OLD, OLD, OLD))
    store.read_snapshot("s")
    commit(other, make_change(other, "b", NEW, NEW, NEW))
    reading, release = Event(), Event()

    def pause_first_read(row):
        if not reading.is_set():
            reading.set()
            assert release.wait(timeout=10)
        return SQLiteStore._version(row)

    monkeypatch.setattr(store, "_version", pause_first_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(store.read_snapshot, "s")
        try:
            assert reading.wait(timeout=10)
            commit(other, make_change(other, "c", NEW, NEW, NEW))
            newer = store.read_snapshot("s")
        finally:
            release.set()
        older = slow.result()
    assert len(older.sources) == len(older.versions) == 2
    assert len(newer.sources) == len(newer.versions) == 3
    assert store.read_snapshot("s") is newer
