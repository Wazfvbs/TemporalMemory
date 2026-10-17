from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from temporal_memory.contracts.graph import EntityAlias, GraphConfig, GraphSnapshot
from temporal_memory.graph import GraphProjector, to_networkx
from temporal_memory.memory import SemanticAnalysis


def test_graph_preserves_parallel_fact_edges_and_user_scope(manager, request_factory):
    pytest.importorskip("networkx")
    manager.ingest(request_factory(predicate="interest"))
    manager.ingest(request_factory("other", offset=1, predicate="reading"))
    manager.ingest(request_factory("foreign", user_id="u2", offset=2, object="保密"))
    snapshot = GraphProjector(manager.store).refresh("u1")
    assert len(snapshot.edges) == 2 and len(snapshot.nodes) == 2
    graph = to_networkx(snapshot)
    assert graph.is_multigraph() and graph.is_directed() and graph.number_of_edges() == 2
    assert all(source.user_id == "u1" for edge in snapshot.edges for source in edge.sources)
    foreign = GraphProjector(manager.store).refresh("u2")
    assert {n.entity_id for n in snapshot.nodes}.isdisjoint(n.entity_id for n in foreign.nodes)
    graph.clear()
    assert to_networkx(snapshot).number_of_edges() == 2


def test_refresh_updates_revision_and_sources_but_preserves_old_snapshot(manager, request_factory):
    first = request_factory()
    manager.ingest(first)
    projector = GraphProjector(manager.store)
    before = projector.refresh("u1")
    manager.ingest(request_factory("duplicate", offset=1))
    merged = projector.refresh("u1")
    assert before.edges[0].edge_id == merged.edges[0].edge_id
    assert len(before.edges[0].sources) == 1 and len(merged.edges[0].sources) == 2
    assert projector.refresh("u1", known_at=first.processed_at) == before.model_copy(update={"known_at": first.processed_at})
    changed = request_factory("change", offset=2, object="世界模型", valid_from=date(2026, 10, 15),
                              source_text="明确改变方向", analysis=SemanticAnalysis(
                                  intent="replace", target_fact_id=first.candidate.fact_id, evidence_text="明确改变"))
    manager.ingest(changed)
    after = projector.refresh("u1")
    old = next(edge for edge in after.edges if edge.revision.fact.fact_id == first.candidate.fact_id)
    assert old.edge_id == before.edges[0].edge_id and old.revision.revision == 2
    assert old.revision.fact.valid_to == date(2026, 10, 14)
    assert len(after.replacements) == 1
    assert after.replacements[0].source == changed.episode
    assert before.edges[0].revision.fact.valid_to is None
    assert projector.refresh("u1", known_at=first.processed_at).replacements == ()


def test_pending_and_ignored_claims_never_become_graph_edges(manager, request_factory):
    first = request_factory()
    manager.ingest(first)
    manager.ingest(request_factory("pending", offset=1, object="歧义"))
    manager.ingest(request_factory("ignored", offset=2, object="丢弃", analysis=SemanticAnalysis(retain=False)))
    snapshot = GraphProjector(manager.store).refresh("u1")
    assert [edge.revision.fact.fact_id for edge in snapshot.edges] == [first.candidate.fact_id]
    assert len(GraphProjector(manager.store).refresh("u1", known_at=first.processed_at - timedelta(seconds=1)).edges) == 0


def test_explicit_aliases_only_and_no_chains(manager, request_factory):
    manager.ingest(request_factory(object="NLP"))
    manager.ingest(request_factory("reading", offset=1, predicate="reading", object="自然语言处理"))
    assert len(GraphProjector(manager.store).refresh("u1").nodes) == 3
    config = GraphConfig(aliases=(EntityAlias(alias="NLP", canonical="自然语言处理"),))
    snapshot = GraphProjector(manager.store, config).refresh("u1")
    assert len(snapshot.nodes) == 2
    assert {edge.revision.fact.object for edge in snapshot.edges} == {"NLP", "自然语言处理"}
    with pytest.raises(ValidationError):
        GraphConfig(aliases=(EntityAlias(alias="A", canonical="B"), EntityAlias(alias="B", canonical="C")))
    with pytest.raises(ValidationError):
        GraphConfig(aliases=(EntityAlias(alias="A", canonical="B"), EntityAlias(alias="A", canonical="C")))


@pytest.mark.parametrize("kind", ["foreign_source", "missing_node", "wrong_endpoint", "missing_source", "future_revision", "invented_audit"])
def test_corrupt_graph_evidence_is_rejected(manager, request_factory, kind):
    manager.ingest(request_factory())
    snapshot = GraphProjector(manager.store).refresh("u1")
    data = snapshot.model_dump(mode="json")
    if kind == "foreign_source":
        data["edges"][0]["sources"][0]["user_id"] = "u2"
    elif kind == "missing_node":
        data["nodes"] = []
    elif kind == "wrong_endpoint":
        data["edges"][0]["dst_entity_id"] = data["edges"][0]["src_entity_id"]
    elif kind == "missing_source":
        data["edges"][0]["sources"] = []
    elif kind == "future_revision":
        data["known_at"] = "2026-01-01T00:00:00Z"
    else:
        data["edges"][0]["revision"]["fact"]["supersedes_fact_id"] = "imaginary"
    import json
    with pytest.raises(ValidationError):
        GraphSnapshot.model_validate_json(json.dumps(data))


def test_projection_reads_one_database_snapshot(manager, request_factory, monkeypatch):
    manager.ingest(request_factory())
    original = manager.store.sources
    called = []
    def sources(*args, **kwargs):
        called.append(manager.store._connection.in_transaction)
        return original(*args, **kwargs)
    monkeypatch.setattr(manager.store, "sources", sources)
    GraphProjector(manager.store).refresh("u1")
    assert called == [True]
    assert not manager.store._connection.in_transaction
    with manager.store.read_snapshot():
        with pytest.raises(RuntimeError, match="read snapshots"):
            manager.store.add_episode(request_factory("blocked").episode)
    with pytest.raises(ValueError):
        with manager.store.read_snapshot():
            raise ValueError("failed read")
    assert not manager.store._connection.in_transaction


def test_reader_does_not_mix_a_concurrent_merge_into_its_snapshot(tmp_path, request_factory, monkeypatch):
    from temporal_memory.memory.manager import MemoryManager
    from temporal_memory.storage import SQLiteStore
    database = tmp_path / "concurrent.sqlite3"
    with SQLiteStore(database) as reader, SQLiteStore(database) as writer:
        reader._connection.execute("PRAGMA journal_mode=WAL")
        MemoryManager(reader).ingest(request_factory())
        original = reader.sources
        def merge_during_projection(*args, **kwargs):
            MemoryManager(writer).ingest(request_factory("merge", offset=1))
            return original(*args, **kwargs)
        monkeypatch.setattr(reader, "sources", merge_during_projection)
        old = GraphProjector(reader).refresh("u1")
        assert len(old.edges[0].sources) == 1
        monkeypatch.setattr(reader, "sources", original)
        assert len(GraphProjector(reader).refresh("u1").edges[0].sources) == 2
