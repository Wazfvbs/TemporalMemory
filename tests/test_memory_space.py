"""Read projection regression: corrections remain requests, never inferred truth."""
from temporal_memory.api.contracts import QuerySpec
from temporal_memory.api.views import memory_view
from temporal_memory.api.memory_space import memory_graph
from temporal_memory.storage.state import StateStore
from test_temporal_semantics import NOW, add, instant
from test_state_integration import POLICY, ingest, manager


def test_explicit_correction_is_visible_without_rewriting_history(monkeypatch):
    monkeypatch.setattr("temporal_memory.api.views.now", lambda: NOW)
    with StateStore(clock=lambda: NOW) as store:
        service = manager(store)
        add(store, "old", "我取得证书的年份是2021年。", "2021", observation=False, modality="historical_fact")
        ingest(service, "old")
        text = "更正：我取得证书的年份是2022年，不是2021年。"
        add(store, "correction", text, "2022", received=instant(6), observation=False)
        result = ingest(service, "correction", intent="replace", target_fact_id="f_old", evidence_text=text)
        assert result.event.action == "CONFIRM"
        history = tuple(store.history("f_old"))
        spec = QuerySpec(kind="graph", known_as_of=NOW)
        view = memory_view(store, POLICY, "u", NOW, spec=spec)
        by_value = {i["assertion"]["memory"]["object"]: i for i in view["memories"]}
        assert by_value["2021"]["memory_status"] == "correction_pending"
        assert by_value["2022"]["memory_status"] == "pending"
        assert by_value["2021"]["corrections"][0]["modality_changed"]
        graph = memory_graph(view["memories"], "u", spec)
        assert {n["label"] for n in graph["nodes"] if n["kind"] == "entity"} == {"user"}
        assert tuple(store.history("f_old")) == history
        # Before knowledge of the correction: no warning, new value or citation.
        before = QuerySpec(kind="graph", known_as_of=instant(5))
        past = memory_view(store, POLICY, "u", before.known_as_of, spec=before)
        assert len(past["memories"]) == 1
        assert not past["memories"][0]["corrections"]
        assert past["memories"][0]["memory_status"] == "recorded"
