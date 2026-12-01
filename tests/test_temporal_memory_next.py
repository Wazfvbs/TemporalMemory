from datetime import datetime, timezone

from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.graph.paths import find_paths
from temporal_memory_next.graph.paths import find_qualified_paths
from temporal_memory_next.graph.projection import project
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.parse import parse_time
from temporal_memory_next.temporal.models import QueryTimeScope


UTC = timezone.utc


def source(session, source_id, text, day=1):
    at = datetime(2026, 11, day, 12, tzinfo=UTC)
    from temporal_memory_next.memory.models import SourceMessage
    return SourceMessage(source_id=source_id, session_id=session, text=text, message_at=at, known_at=at)


def test_new_backend_does_not_need_legacy_database(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    assert store.snapshot("missing") == ()


def test_preferences_are_aggregated_without_forcing_single_value(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    adapter = MockSemanticAdapter()
    writer = WriteApplication(store=store, semantic=adapter)
    writer.remember(source("s", "m1", "我喜欢 Python"))
    writer.remember(source("s", "m2", "我也喜欢Go，先前说的Python也依然喜欢。", 2))
    records = store.snapshot("s")
    assert {(r.content.relation, r.content.object) for r in records} == {("喜欢", "Python"), ("喜欢", "Go")}
    assert len(next(r for r in records if r.content.object == "Python").source_ids) == 2


def test_project_scope_is_part_of_memory_identity(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "在自然语言处理项目中，我使用 Python"))
    writer.remember(source("s", "m2", "在游戏项目中，我使用 Python", 2))
    records = store.snapshot("s")
    assert len(records) == 2
    assert {dict(r.content.context)["project"] for r in records} == {"自然语言处理项目", "游戏项目"}


def test_explicit_correction_keeps_version_history(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "星河-01项目截止日期是2026-09-10"))
    writer.remember(source("s", "m2", "星河-01项目截止日期有误，截止日期是2026-10-15", 2))
    records = store.snapshot("s")
    assert len(records) == 1
    assert records[0].content.object == "2026-10-15"
    assert len(store.versions(records[0].memory_id)) == 2


def test_query_returns_multiple_preferences_without_graph(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    adapter = MockSemanticAdapter()
    writer = WriteApplication(store=store, semantic=adapter)
    writer.remember(source("s", "m1", "我喜欢 Python"))
    writer.remember(source("s", "m2", "我喜欢 Go", 2))
    query = QueryApplication(store=store, semantic=adapter)
    result = query.ask(QueryRequest(session_id="s", question="我喜欢哪些编程语言",
                                    reference_at=datetime(2026, 11, 3, tzinfo=UTC)))
    assert result.status == "supported"
    assert "Python" in result.text and "Go" in result.text
    assert len(result.memory_citations) == len(result.version_citations) == 2
    assert result.evidence.paths == ()


def test_strict_history_keeps_unknown_boundary_as_witness(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "我喜欢 Python"))
    query = QueryApplication(store=store, semantic=MockSemanticAdapter())
    result = query.ask(QueryRequest(session_id="s", question="2026-01-01 我喜欢什么编程语言",
                                    reference_at=datetime(2026, 11, 3, tzinfo=UTC)))
    assert result.status == "unknown"
    assert result.evidence.witnesses
    assert result.evidence.qualifications[0].reason == "valid_start_unknown"


def test_graph_path_qualification_uses_shared_time_rule(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "我在自然语言处理项目中使用 Python"))
    records = store.snapshot("s")
    graph = project(records)
    paths = find_qualified_paths(
        graph, records,
        QueryTimeScope(mode="strict_history", reference_at=datetime(2026, 11, 3, tzinfo=UTC),
                       valid_on=datetime(2026, 1, 1).date()),
        start=next(node.node_id for node in graph.nodes if node.label == "我"), max_hops=1,
    )
    assert paths
    assert all(result.status == "unknown" for _, result in paths)


def test_rebuild_api_runs_new_use_cases(tmp_path):
    from fastapi.testclient import TestClient
    from temporal_memory_next.api import create_app

    client = TestClient(create_app(tmp_path / "api.sqlite3"))
    session = client.post("/api/rebuild/sessions", json={"session_id": "api-test"})
    assert session.status_code == 200
    message = client.post("/api/rebuild/sessions/api-test/messages", json={"text": "我喜欢 Python"})
    assert message.status_code == 200
    stages = {event["stage"] for event in message.json()["events"]}
    assert stages >= {"source", "semantic", "retrieval", "decision", "commit"}
    assert "graph_projection" not in stages  # projection is a separate read, not a second write
    query = client.post("/api/rebuild/sessions/api-test/queries", json={"question": "我喜欢什么编程语言"})
    assert query.status_code == 200
    assert query.json()["result"]["evidence"]["records"]
    assert client.get("/api/rebuild/sessions/api-test/graph").status_code == 200
    run_id = query.json()["run_id"]
    assert client.get(f"/api/rebuild/runs/{run_id}").status_code == 200
    assert "data:" in client.get(f"/api/rebuild/runs/{run_id}/events").text
    assert client.get("/?backend=next").status_code == 200


def test_graph_is_rebuildable_from_memory_views(tmp_path):
    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "在自然语言处理项目中，我使用 Python"))
    graph = project(store.snapshot("s"))
    assert any(edge.relation == "使用" for edge in graph.edges)
    start = next(node.node_id for node in graph.nodes if node.label == "我")
    assert find_paths(graph, start, max_hops=2)


def test_unknown_boundary_does_not_become_validity(tmp_path):
    annotation = parse_time("上周开始", reference_at=datetime(2026, 11, 3, tzinfo=UTC))
    assert annotation.uncertainty == "unknown_boundary"
    assert annotation.valid_from is None


def test_retrieval_and_semantic_adapters_are_replaceable(tmp_path):
    from temporal_memory_next.retrieval.ranking import StableObjectRanking
    from temporal_memory_next.retrieval.search import MemoryRetriever
    from temporal_memory_next.semantic.mock import RecordedResponseAdapter

    store = SQLiteStore(tmp_path / "next.sqlite3")
    writer = WriteApplication(store=store, semantic=MockSemanticAdapter())
    writer.remember(source("s", "m1", "我喜欢 Python"))
    records = store.snapshot("s")
    ranked = StableObjectRanking().rank(MemoryRetriever().find_for_query(
        MockSemanticAdapter().interpret("我喜欢什么", reference_at=datetime(2026, 11, 3, tzinfo=UTC)), records))
    assert ranked.candidates[0].content.object == "Python"
    from temporal_memory_next.retrieval.contracts import Coverage
    from temporal_memory_next.semantic.contracts import AnswerContext

    replay = RecordedResponseAdapter({("answer", "我喜欢什么"): {"text": "回放回答", "version_citations": ()}})
    context = AnswerContext(status="supported", facts=records,
                            coverage=Coverage(visible_count=len(records), returned_count=len(records)))
    assert replay.answer("我喜欢什么", context).text == "回放回答"
