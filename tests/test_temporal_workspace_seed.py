"""Synthetic fixtures must exercise real temporal/source boundaries, without LLMs."""
from datetime import datetime, timezone, date
import importlib.util
import json
from pathlib import Path

import pytest

from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.providers.config import load_settings
from temporal_memory.storage.state import StateStore
from temporal_memory.api.views import memory_view
from temporal_memory.api.memory_space import memory_graph
from temporal_memory.api.contracts import QuerySpec
from temporal_memory.contracts.state_graph import StateGraphQuery
from temporal_memory.graph.state import StateGraphService

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("workspace_seed", ROOT / "scripts/seed_temporal_workspace.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
DATA = json.loads(module.DEFAULT_SEED.read_text(encoding="utf-8"))
POLICY = load_settings(ROOT / "configs/assertion.runtime.v3.json").policy


@pytest.fixture(scope="module", params=["temporal-workspace-v3", "temporal-workspace-v3.1"])
def database(tmp_path_factory, request):
    path = tmp_path_factory.mktemp("seed") / "workspace.sqlite3"
    imported = datetime.now(timezone.utc)
    seed = json.loads((ROOT / "data/seeds" / request.param / "sources.json").read_text(encoding="utf-8"))
    result = module.build_database(path, "seed-test", seed, imported)
    return path, imported, result


def history(store, day, cutoff):
    return StateMemoryManager(store, POLICY).preview_state(TemporalRequest(
        user_id="seed-test", subject="user", predicate="primary_residence",
        mode="strict_history", valid_on=date.fromisoformat(day),
        known_as_of=datetime.fromisoformat(cutoff + "T23:59:59+08:00"),
        evaluated_at=store.now(), interpretation="reanalysis"))


def test_seed_counts_provenance_and_no_model_traces(database):
    path, imported, result = database
    assert result["source_count"] == 52
    assert result["assertion_count"] == 55
    with StateStore(path, read_only=True) as store:
        assert len(store.list_episodes("seed-test")) == 52
        assert not store.attempts("seed-test")
        assert all(e.source_type in {"synthetic_seed_v3", "synthetic_seed_v3.1"} for e in store.list_episodes("seed-test"))
        assert all(a.created_at == imported for a in store.annotations("seed-test", evaluated_at=store.now()))
        apple = next(a for a in store.assertions("seed-test") if a.assertion_id.endswith("E01.1"))
        assert apple.memory.valid_from is None  # the old unsupported date is not copied
        assert apple.raw_memory["entity_type"] == "food"
        assert not any(e.source_text == "我喜欢哪些编程语言" for e in store.list_episodes("seed-test"))


def test_four_residence_intervals_and_late_evidence(database):
    with StateStore(database[0], read_only=True) as store:
        for day, value in [("2025-03-01", "北京"), ("2025-10-01", "上海"),
                           ("2026-05-01", "苏州"), ("2026-08-07", "杭州")]:
            answer = history(store, day, "2026-10-29")
            assert (answer.status, answer.value) == ("supported", value)
        assert history(store, "2026-05-01", "2026-07-03").status == "unknown"
        later = history(store, "2026-05-01", "2026-07-05")
        assert later.value == "苏州"
        assert "seed_v3_assertion_E24.1" in later.assertion_ids
        assert history(store, "2026-07-15", "2026-10-03").status == "unknown"
        assert history(store, "2026-07-15", "2026-10-29").value == "杭州"


def test_source_coverage_does_not_invent_continuity(database):
    with StateStore(database[0], read_only=True) as store:
        annotations = {a.assertion_id: a for a in store.annotations("seed-test", evaluated_at=store.now())}
        for key in ("E41.1", "E42.1"):
            a = annotations["seed_v3_assertion_" + key]
            assert a.asserted_on is not None and a.coverage_start is None
        assert annotations["seed_v3_assertion_E51.1"].coverage_start is None
        assert annotations["seed_v3_assertion_E27.1"].observed_at is None
        assert history(store, "2026-11-15", "2026-10-29").status == "unknown"
        correction = store.get_outcome("seed_v3_write_E50.1")
        assert correction.event.action == "CONFIRM"
        assert store.get_outcome("seed_v3_write_E43.1").event.action == "MERGE"
        assert store.get_outcome("seed_v3_write_E48.1").event.action == "SUPERSEDE"
        versions = store.history("seed_v3_fact_E47.1")
        assert len(versions) == 2 and versions[0].fact.valid_to is None
        latest = StateMemoryManager(store, POLICY).preview_state(TemporalRequest(
            user_id="seed-test", subject="user", predicate="primary_residence",
            mode="latest_known", known_as_of=store.now(), reference_at=store.now(),
            evaluated_at=store.now(), interpretation="reanalysis"))
        assert latest.value == "杭州"


def test_views_keep_all_sources_and_graph_has_no_dangling_edges(database):
    with StateStore(database[0], read_only=True) as store:
        cutoff = store.now()
        query = QuerySpec(kind="graph", known_as_of=cutoff)
        view = memory_view(store, POLICY, "seed-test", cutoff, spec=query)
        assert len(view["items"]) == 55
        assert len(view["memories"]) >= 48
        graph = memory_graph(view["memories"], "seed-test", query)
        ids = {n["id"] for n in graph["nodes"]}
        assert all(e["source"] in ids and e["target"] in ids for e in graph["edges"])
        assert not graph["incomplete"]


def test_seed_graph_temporal_paths_and_condition_scope(database):
    with StateStore(database[0], read_only=True) as store:
        def paths(target, day, predicates, conditions=frozenset()):
            return StateGraphService(store, POLICY).query(StateGraphQuery(
                user_id="seed-test", start="user", target=target,
                mode="strict_history", valid_on=date.fromisoformat(day),
                known_as_of=datetime.fromisoformat("2026-10-29T23:59:59+08:00"),
                evaluated_at=store.now(), interpretation="reanalysis", include_uncertain=False,
                predicates=frozenset(predicates), satisfied_conditions=conditions))[1]
        good = paths("Go", "2026-09-01", ["participates_in", "uses_language"])
        assert any(len(p.steps) == 2 and p.status == "supported" for p in good.paths)
        incompatible = paths("Rust", "2026-02-01", ["participates_in", "uses_language"])
        assert not incompatible.paths
        missing_condition = paths("Notion", "2026-06-15", ["uses"])
        assert not missing_condition.paths
        with_condition = paths("Notion", "2026-06-15", ["uses"], frozenset({"团队文档"}))
        assert any(p.status == "supported" for p in with_condition.paths)


def test_clock_revision_preserves_sources_intervals_and_query_protocol():
    folder = ROOT / "data/seeds/temporal-workspace-v3.1"
    revision = json.loads((folder / "sources.json").read_text(encoding="utf-8"))
    times = [s["recorded_at"] for s in revision["sources"]]
    assert len(set(times)) == 52 and len({t[:10] for t in times}) == 39
    for old, new in zip(DATA["sources"], revision["sources"], strict=True):
        assert (old["id"], old["text"], old["claims"]) == (new["id"], new["text"], new["claims"])
        assert new["timestamp_revision"]["previous_recorded_at"] == old["recorded_at"]
        if any(c.get("observation") for c in new["claims"]):
            assert old["recorded_at"][:10] == new["recorded_at"][:10]
        for claim in new["claims"]:
            if claim.get("end"):
                assert claim["end"] <= new["recorded_at"][:10]
    assert (folder / "queries.json").read_bytes() == (module.DEFAULT_SEED.parent / "queries.json").read_bytes()
