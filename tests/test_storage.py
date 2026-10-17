import sqlite3
from datetime import date

import pytest

from temporal_memory.storage import SQLiteStore
from temporal_memory.contracts import UpdateAction
from temporal_memory.memory import PolicyConfig, SemanticAnalysis
from temporal_memory.memory.manager import MemoryManager


def test_episode_survives_reopen_and_is_not_overwritten(tmp_path, episode_factory):
    path = tmp_path / "memory.sqlite3"
    episode = episode_factory()
    with SQLiteStore(path) as store:
        with store.transaction():
            store.add_episode(episode)
        with pytest.raises(ValueError, match="different content"):
            with store.transaction():
                store.add_episode(episode_factory(source_text="改写来源"))
    with SQLiteStore(path) as store:
        assert store.get_episode("e1") == episode


def test_source_write_rolls_back_with_transaction(episode_factory):
    with SQLiteStore() as store:
        with pytest.raises(RuntimeError, match="failure"):
            with store.transaction():
                store.add_episode(episode_factory())
                raise RuntimeError("failure")
        assert store.get_episode("e1") is None


def test_sources_are_scoped_to_user(episode_factory):
    with SQLiteStore() as store:
        with store.transaction():
            store.add_episode(episode_factory("one"))
            store.add_episode(episode_factory("two", user_id="u2"))
        assert [ep.episode_id for ep in store.list_episodes("u1")] == ["one"]


def test_facts_versions_and_pending_survive_reopen(tmp_path, request_factory):
    path = tmp_path / "memory.sqlite3"
    config = PolicyConfig(single_valued_predicates=frozenset({"primary_research_direction"}))
    add = request_factory()
    change = request_factory(
        "change", offset=1, object="世界模型", valid_from=date(2026, 10, 15),
        source_text="明确改为世界模型", analysis=SemanticAnalysis(
            intent="replace", target_fact_id="fact_r1", evidence_text="明确改为",
        ),
    )
    pending = request_factory("pending", offset=2, object="计算机视觉")
    with SQLiteStore(path) as store:
        manager = MemoryManager(store, config)
        manager.ingest(add)
        result = manager.ingest(change)
        assert manager.ingest(pending).event.action is UpdateAction.CONFIRM
    with SQLiteStore(path) as store:
        manager = MemoryManager(store, config)
        assert manager.ingest(change) == result  # replay does not append a new version
        assert store.get_outcome("change").policy_config == config
        assert len(store.history("fact_r1")) == 2
        assert len(store.pending("u1")) == 1
        assert len(store.list_outcomes("u1")) == 3
        assert store.sources("fact_change")[0].episode_id == "episode_change"
        assert manager.accepted("u1", known_at=add.processed_at) == (add.candidate,)


def test_sql_cannot_overwrite_a_stored_snapshot(tmp_path, request_factory):
    path = tmp_path / "memory.sqlite3"
    with SQLiteStore(path) as store:
        MemoryManager(store).ingest(request_factory())
    with sqlite3.connect(path) as raw:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            raw.execute("UPDATE fact_revisions SET payload = '{}' WHERE fact_id = 'fact_r1'")


def test_two_connections_recheck_latest_state_under_write_lock(tmp_path, request_factory):
    path = tmp_path / "memory.sqlite3"
    config = PolicyConfig(single_valued_predicates=frozenset({"primary_research_direction"}))
    with SQLiteStore(path) as one, SQLiteStore(path) as two:
        first, second = MemoryManager(one, config), MemoryManager(two, config)
        first.ingest(request_factory())
        # The second connection must read the committed snapshot, even though
        # it was opened before the first connection's write.
        outcome = second.ingest(request_factory("conflict", offset=1, object="世界模型"))
        assert outcome.event.action is UpdateAction.CONFIRM
        assert len(first.accepted("u1")) == 1
