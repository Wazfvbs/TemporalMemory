"""End-to-end contract checks using local responses and isolated SQLite fixtures."""

from datetime import date, datetime, timedelta, timezone
import json
import sqlite3

import pytest

from temporal_memory_next.adapters.observation import ObservationRecorder
from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.answer import answer_context
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import BrowseRequest, EvidenceBudget, QueryRequest
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.memory.models import ComparisonResult
from temporal_memory_next.retrieval.contracts import Coverage, QueryBinding, QueryNeed
from temporal_memory_next.semantic.answer_size import answer_input_token_bound
from temporal_memory_next.semantic.contracts import AnswerContext, AnswerDraft
from temporal_memory_next.semantic.mock import MockSemanticAdapter, RecordedResponseAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


AT = datetime(2026, 4, 2, 12, tzinfo=timezone.utc)


def source(text, sid="source-1"):
    return SourceMessage(source_id=sid, session_id="s", text=text, message_at=AT, known_at=AT)


class LocalResponseTransport:
    """Exercise the real semantic DTO conversion, without a network transport."""

    def __init__(self, handlers):
        self.handlers, self.calls = handlers, []

    def complete(self, *, task, payload):
        inputs = json.loads(payload["messages"][1]["content"])
        self.calls.append((task, inputs))
        handler = self.handlers[task]
        return handler(inputs) if callable(handler) else handler


@pytest.fixture
def mixed_preferences(tmp_path):
    store = SQLiteStore(tmp_path / "preferences.sqlite3")
    transport = LocalResponseTransport({"compare": {"relation": "new"}})
    writer = WriteApplication(store=store, semantic=RemoteSemanticAdapter(transport), clock=lambda: AT)
    for obj, kind, relation in (
        ("苹果", "fruit", "喜欢"), ("面条", "food", "喜欢吃"),
        ("Python", "programming_language", "喜欢"), ("Rust", "programming_language", "喜欢"),
    ):
        message = source(f"我{relation}{obj}", sid=obj)
        transport.handlers["extract"] = {"assertions": [{"quote": message.text, "content": {
            "subject": "我", "relation": relation, "object": obj, "object_type": kind, "modality": "preference",
        }}]}
        assert writer.remember(message).status == "completed"
    return store


@pytest.mark.parametrize("question,relation,object_type,bound,expected", [
    pytest.param("我喜欢吃什么", "喜欢吃", None, ("苹果", "面条"), ("苹果", "面条"), id="verb-across-types"),
    pytest.param("我喜欢什么水果", "喜欢", "fruit", ("苹果",), ("苹果",), id="explicit-fruit"),
    pytest.param("我喜欢什么编程语言", "喜欢", "programming_language", ("Python", "Rust"), ("Python", "Rust"),
                 id="explicit-language"),
    pytest.param("我喜欢什么水果", "喜欢", "fruit", ("苹果", "面条"), ("苹果",), id="bind-includes-wrong-type"),
])
def test_preference_query_object_type(mixed_preferences, question, relation, object_type, bound, expected):
    versions = {row.content.object: row.current_version_id for row in mixed_preferences.snapshot("s")}
    # Reference replies stand in for the two model decisions. The application
    # still retrieves visible candidates, qualifies bound versions and resolves citations.
    transport = LocalResponseTransport({
        "interpret": {"relation": relation, "object_type": object_type, "modality": "preference", "wants_list": True},
        "bind": {"direct_version_ids": [versions[obj] for obj in bound]},
        "answer": lambda inputs: {
            "text": "、".join(row["content"]["object"] for row in inputs["context"]["facts"]),
            "version_citations": [row["current_version_id"] for row in inputs["context"]["facts"]],
        },
    })
    result = QueryApplication(store=mixed_preferences, semantic=RemoteSemanticAdapter(transport)).ask(
        QueryRequest(session_id="s", question=question, reference_at=AT))
    assert [task for task, _ in transport.calls] == ["interpret", "bind", "answer"]
    bind_inputs = transport.calls[1][1]
    assert bind_inputs["question"] == question
    assert bind_inputs["need"]["object_type"] == object_type and bind_inputs["need"]["relation"] == relation
    assert {row["content"]["object"] for row in bind_inputs["candidates"]} == {"苹果", "面条", "Python", "Rust"}
    assert result.status == "supported" and result.answer_mode == "model"
    assert {row.content.object for row in result.evidence.records} == set(expected)
    assert set(result.source_citations) == set(expected)
    assert set(result.version_citations) == {versions[obj] for obj in expected}
    assert {q.version_id for q in result.evidence.qualifications if q.reason == "object_type_mismatch"} == {
        versions[obj] for obj in set(bound) - set(expected)
    }


@pytest.mark.parametrize("question,gaps,status,text", [
    pytest.param("我喜欢吃什么", [], "supported", "你喜欢吃面条，也喜欢苹果。", id="complete-preferences"),
    pytest.param("我喜欢吃什么，分别是谁推荐的？", ["缺少推荐人的记录"], "partial",
                 "你喜欢吃面条和苹果，推荐人没有记录。", id="missing-recommenders"),
])
def test_preference_binding_gaps_reach_answer_context(mixed_preferences, question, gaps, status, text):
    versions = {row.content.object: row.current_version_id for row in mixed_preferences.snapshot("s")}
    foods = ("面条", "苹果")
    food_versions = [versions[obj] for obj in foods]

    def select_foods(rows, key):
        by_object = {row["content"]["object"]: row[key] for row in rows}
        return [by_object[obj] for obj in foods]

    transport = LocalResponseTransport({
        "interpret": {"relation": "喜欢吃", "object_type": None, "modality": "preference", "wants_list": True},
        "bind": lambda inputs: {"direct_version_ids": select_foods(inputs["candidates"], "version_id"), "gaps": gaps},
        "answer": lambda inputs: {"text": text,
                                  "version_citations": select_foods(inputs["context"]["facts"], "current_version_id")},
    })
    result = QueryApplication(store=mixed_preferences, semantic=RemoteSemanticAdapter(transport)).ask(
        QueryRequest(session_id="s", question=question, reference_at=AT))

    assert [task for task, _ in transport.calls] == ["interpret", "bind", "answer"]
    bind_inputs = transport.calls[1][1]
    assert bind_inputs["question"] == question
    assert {row["content"]["object"] for row in bind_inputs["candidates"]} == {"苹果", "面条", "Python", "Rust"}
    assert result.query_binding.direct_version_ids == tuple(food_versions)
    assert result.query_binding.gaps == result.evidence.gaps == tuple(gaps)

    context = transport.calls[2][1]["context"]
    assert {row["current_version_id"] for row in context["facts"]} == {"f1", "f2"}
    assert {row["content"]["object"] for row in context["facts"]} == {"面条", "苹果"}
    assert context["gaps"] == gaps
    assert result.status == context["status"] == status
    assert context["coverage"]["enumeration_complete"] is (status == "supported")
    assert result.answer_mode == "model" and result.text == text
    assert result.version_citations == tuple(food_versions)


def ask_about_statements(tmp_path, question, need, statements, *, bind_paths=False):
    message = source("。".join(text for text, *_ in statements) + "。")
    assertions = [{"quote": text, "content": {"subject": "我", "relation": relation, "object": obj, **attributes}}
                  for text, relation, obj, attributes in statements]

    def bind(inputs):
        rows = inputs["candidates"]
        if bind_paths:
            return {"paths": [{"start": "我", "target": row["content"]["object"], "version_ids": [row["version_id"]]}
                              for row in rows]}
        return {"direct_version_ids": [row["version_id"] for row in rows]}

    transport = LocalResponseTransport({
        "extract": {"assertions": assertions}, "compare": {"relation": "new"},
        "interpret": need, "bind": bind,
        "answer": lambda inputs: {"text": "本地回答", "version_citations": [
            row["current_version_id"] for row in inputs["context"]["facts"] + inputs["context"]["witnesses"]]},
    })
    adapter = RemoteSemanticAdapter(transport)
    store = SQLiteStore(tmp_path / "activities.sqlite3")
    assert WriteApplication(store=store, semantic=adapter).remember(message).status == "completed"
    result = QueryApplication(store=store, semantic=adapter).ask(
        QueryRequest(session_id="s", question=question, reference_at=AT))
    task, inputs = transport.calls[-1]
    assert task == "answer" and result.answer_mode == "model"
    return result, inputs["context"]


def test_yes_no_query_keeps_multiple_affirmed_facts(tmp_path):
    result, context = ask_about_statements(tmp_path, "我是否已经启动半马训练？", {
        "polarity": None, "modality": "fact", "as_stated": False,
    }, [
        ("我开始半马首训", "开始", "半马首训", {}),
        ("我完成15公里长跑", "完成", "15公里长跑", {}),
    ])
    assert result.status == "supported" and result.evidence.gaps == ()
    assert {r["content"]["object"] for r in context["facts"]} == {"半马首训", "15公里长跑"}
    assert {r["content"]["polarity"] for r in context["facts"]} == {"affirmed"}


def test_open_action_query_keeps_advice_and_intention_with_their_modalities(tmp_path):
    result, context = ask_about_statements(tmp_path, "我需要针对健康问题进行哪些生活方式调整？", {
        "modality": None, "as_stated": True, "wants_list": True,
    }, [
        ("我收到减少高脂饮食的医嘱", "收到医嘱", "减少高脂饮食", {"modality": "fact"}),
        ("我打算重启饮食记录", "重启", "饮食记录", {"modality": "plan"}),
    ])
    assert result.status == "supported" and context["witnesses"] == []
    assert {(r["content"]["object"], r["content"]["modality"]) for r in context["facts"]} == {
        ("减少高脂饮食", "fact"), ("饮食记录", "plan"),
    }


def test_observed_query_shares_one_dated_source_across_twelve_full_quotes(tmp_path):
    store = SQLiteStore(tmp_path / "training.sqlite3")
    objects = [f"第{i}项练习" for i in range(1, 13)]
    daily = source("今天完成了" + "、".join(objects) + "。" + "训练日志补充说明。" * 230)
    daily = daily.model_copy(update={"message_at": AT - timedelta(days=1)})
    wire = {}

    class Transport(LocalResponseTransport):
        def complete(self, *, task, payload):
            wire[task] = payload["messages"]
            return super().complete(task=task, payload=payload)

    transport = Transport({
        "extract": {"assertions": [{"quote": daily.text, "content": {
            "subject": "我", "relation": "完成", "object": obj,
        }} for obj in objects]},
        "compare": {"relation": "new"},
        "interpret": {"relation": "完成", "wants_list": True},
        "bind": lambda inputs: {"direct_version_ids": [r["version_id"] for r in inputs["candidates"]]},
        "answer": lambda inputs: {"text": "已完成十二项练习。", "version_citations": [
            r["current_version_id"] for r in inputs["context"]["facts"]]},
    })
    semantic = RemoteSemanticAdapter(transport)
    assert len(WriteApplication(store=store, semantic=semantic).remember(daily).commits) == 12
    store.save_source(source("同会话里另一条未被引用的消息。", sid="unreferenced"))

    recorder = ObservationRecorder(tmp_path / "observation")
    observed = recorder.wrap(semantic, "S", ("interpret", "bind", "answer"))
    question = "我完成了哪些练习？"
    budget = EvidenceBudget(max_model_tokens=45_000)
    with recorder.run("training", "query", question):
        result = QueryApplication(store=store, semantic=observed).ask(QueryRequest(
            session_id="s", question=question, reference_at=AT, evidence_budget=budget))

    assert result.status == "supported" and result.answer_mode == "model"
    assert result.evidence.page is None and len(result.version_citations) == 12
    expected = {"source_id": daily.source_id, "message_at": daily.message_at.isoformat(), "text": daily.text}
    bound = json.loads(wire["bind"][1]["content"])
    assert bound["sources"] == [expected]
    assert len(bound["candidates"]) == 12 and all(r["source_ids"] == [daily.source_id] for r in bound["candidates"])
    # Check the application-facing call too, before Remote filters its inputs.
    bind_span = next(span for span in recorder.read("training")["spans"] if span["name"] == "S.bind")
    artifact = recorder.directory / "artifacts" / (bind_span["input_ref"] + ".json")
    bind_sources = json.loads(artifact.read_text(encoding="utf-8"))["kwargs"]["sources"]
    assert [s["source_id"] for s in bind_sources] == [daily.source_id]

    answered = json.loads(wire["answer"][1]["content"])
    assert answered["sources"] == [{**expected, "known_at": daily.known_at.isoformat()}]
    for row in answered["context"]["facts"]:
        assert row["direct_support"][0]["quote"] == {"source_id": daily.source_id, "start": 0, "end": len(daily.text)}
    context = answer_context(result.evidence)
    assert all(row.direct_support[0].quote.text == daily.text for row in context.facts)
    usage = result.evidence.usage
    assert usage.input_token_bound == 128 + sum(len(m["content"].encode("utf-8")) for m in wire["answer"])
    assert usage.input_token_bound + usage.reserved_output_tokens <= budget.max_model_tokens
    full_quote_bound = answer_input_token_bound(question, context, semantic.protocol, semantic.prompt_version)
    assert full_quote_bound + usage.reserved_output_tokens > budget.max_model_tokens


@pytest.mark.parametrize("bind_paths", [False, True], ids=["direct", "path"])
def test_only_mismatched_statements_reach_answer_as_witnesses(tmp_path, bind_paths):
    result, context = ask_about_statements(tmp_path, "查找我已实际执行的训练", {
        "modality": "fact", "polarity": "affirmed",
    }, [
        ("我计划恢复晨跑", "恢复", "晨跑", {"modality": "plan"}),
        ("我没有去游泳", "参加", "游泳", {"polarity": "negated"}),
    ], bind_paths=bind_paths)
    assert result.status == context["status"] == "unknown" and context["facts"] == []
    assert set(context["gaps"]) == {"modality_mismatch", "polarity_mismatch"}
    reasons = {q["version_id"]: q["reason"] for q in context["qualifications"]}
    assert {q["status"] for q in context["qualifications"]} == {"not_applicable"}
    assert {r["content"]["object"]: reasons[r["current_version_id"]] for r in context["witnesses"]} == {
        "晨跑": "modality_mismatch", "游泳": "polarity_mismatch",
    }
    assert result.source_citations == ("source-1",)


def test_observation_precision_survives_write_history_query_and_answer_context(tmp_path):
    src = source("2026-04-01，我观察到自己住在杭州。")
    need = {"relation": "居住", "mode": "strict_history", "valid_on": "2026-04-01"}
    transport = LocalResponseTransport({
        "extract": {"assertions": [{"quote": src.text, "content": {
            "subject": "我", "relation": "居住", "object": "杭州", "modality": "fact",
            "time": [{"role": "observed", "value": "2026-04-01", "precision": "day", "basis": "2026-04-01"}],
        }}]},
        "interpret": lambda inputs: need,
        "bind": lambda inputs: {"direct_version_ids": [r["version_id"] for r in inputs["candidates"]]},
        "answer": lambda inputs: {"text": "已有观察，但不能补出事实持续区间。",
            "version_citations": [r["current_version_id"] for r in
                                  (*inputs["context"]["facts"], *inputs["context"]["witnesses"])]},
    })
    adapter = RemoteSemanticAdapter(transport)
    store = SQLiteStore(tmp_path / "observation.sqlite3")
    write = WriteApplication(store=store, semantic=adapter).remember(src)
    assert write.status == "completed" and len(write.commits) == 1
    stored = store.snapshot("s")[0]
    assert stored.content.time.observed_on == date(2026, 4, 1)
    assert stored.content.time.observed_at is stored.content.time.valid_from is stored.content.time.valid_to is None
    assert stored.content.time.claims[0].basis == "2026-04-01"

    result = QueryApplication(store=store, semantic=adapter).ask(QueryRequest(
        session_id="s", question="2026-04-01我住在哪里？", reference_at=AT, known_as_of=AT))
    context = transport.calls[-1][1]["context"]
    assert result.status == "unknown" and result.answer_mode == "model"
    assert context["facts"] == [] and len(context["witnesses"]) == 1
    assert context["qualifications"][0]["reason"] == "valid_start_unknown"
    assert context["gaps"] == ["time_not_proven"]
    assert result.version_citations == (stored.current_version_id,)
    assert result.memory_citations == (stored.memory_id,)
    assert result.source_citations == (src.source_id,)
    assert [task for task, _ in transport.calls] == ["extract", "interpret", "bind", "answer"]

    need.clear()
    need.update(relation="居住", mode="latest_known")
    latest = QueryApplication(store=store, semantic=adapter).ask(QueryRequest(
        session_id="s", question="我目前已知住在哪里？", reference_at=AT))
    assert latest.status == "supported" and latest.evidence.records[0].content.object == "杭州"
    assert store.snapshot("s")[0].content.time.valid_to is None


def test_missing_history_date_stops_before_database_binding_and_answer_model():
    class UnusedStore:
        def read_snapshot(self, *args):
            pytest.fail("a clarification must not read the memory database")

    transport = LocalResponseTransport({"interpret": {"relation": "居住", "mode": "strict_history"}})
    events = []
    result = QueryApplication(store=UnusedStore(), semantic=RemoteSemanticAdapter(transport)).ask(
        QueryRequest(session_id="s", question="当时我住在哪里？", reference_at=AT),
        on_stage=lambda *event, **metadata: events.append((event, metadata)))
    assert result.status == "needs_clarification" and result.answer_mode == "clarification"
    assert result.query_need.mode == "strict_history" and result.query_need.valid_on is None
    assert result.evidence.gaps == ("strict_history_requires_valid_on",)
    assert result.version_citations == result.memory_citations == result.source_citations == ()
    assert [task for task, _ in transport.calls] == ["interpret"]
    assert [(event[0], event[1]) for event, _ in events] == [
        ("interpret", "started"), ("interpret", "completed"),
        ("clarification", "started"), ("clarification", "completed"),
        ("retrieval", "skipped"), ("binding", "skipped"),
        ("qualification", "skipped"), ("answer", "skipped"),
    ]


def test_partial_commit_retains_exact_progress_and_failure_proposal(tmp_path):
    store = SQLiteStore(tmp_path / "partial.sqlite3")
    with sqlite3.connect(store.path) as connection:
        connection.execute("""CREATE TRIGGER reject_go BEFORE INSERT ON versions
            WHEN json_extract(NEW.content_json, '$.object') = 'Go'
            BEGIN SELECT RAISE(ABORT, 'injected_go_failure'); END""")
    src = source("我喜欢 Python、Go、Rust。")
    events = []
    with pytest.raises(StageFailure, match="injected_go_failure") as caught:
        WriteApplication(store=store, semantic=MockSemanticAdapter()).remember(
            src, on_stage=lambda *event, **metadata: events.append((event, metadata)))
    failure = caught.value
    progress = failure.result
    assert failure.error.stage == "commit" and failure.error.proposal_id == src.source_id + ":p1"
    assert isinstance(failure.__cause__, sqlite3.IntegrityError)
    assert progress.status == "partial" and progress.source_saved
    assert len(progress.proposals) == 3 and len(progress.commits) == len(progress.changes) == 1
    assert progress.pending_proposal_ids == (src.source_id + ":p1", src.source_id + ":p2")
    assert [r.content.object for r in store.snapshot("s")] == ["Python"]
    assert store.source(src.source_id) == src
    commits = [(event, metadata) for event, metadata in events if event[0] == "commit"]
    assert [event[1] for event, _ in commits] == ["started", "completed", "started", "failed"]
    assert commits[0][1]["step_id"] == commits[1][1]["step_id"]
    assert commits[2][1]["step_id"] == commits[3][1]["step_id"]
    assert commits[0][1]["step_id"] != commits[2][1]["step_id"]
    assert all(metadata["proposal_id"] != src.source_id + ":p2" for _, metadata in events)


def test_existing_database_time_json_is_read_without_migration(tmp_path):
    path = tmp_path / "previous-schema.sqlite3"
    store = SQLiteStore(path)
    WriteApplication(store=store, semantic=MockSemanticAdapter()).remember(source("我喜欢 Python。"))
    with sqlite3.connect(path) as connection:
        content = json.loads(connection.execute("SELECT content_json FROM versions").fetchone()[0])
        # A locally generated old-format fixture, never a repository archive.
        content["time"] = {"observed_at": "2026-04-01T10:00:00", "valid_from": None,
                           "valid_to": None, "expression": "old observation", "uncertainty": "unknown_boundary"}
        raw = json.dumps(content, ensure_ascii=False)
        connection.execute("UPDATE versions SET content_json=?", (raw,))
        connection.execute("UPDATE memories SET content_json=?", (raw,))
        schema_before = connection.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall()
        versions_before = connection.execute("SELECT * FROM versions").fetchall()

    reopened = SQLiteStore(path)
    view = BrowseApplication(store=reopened).browse(BrowseRequest(session_id="s"))
    assert len(view.records) == 1 and view.records[0].content.time.observed_on is None
    assert view.records[0].content.time.claims == ()
    answer = QueryApplication(store=reopened, semantic=MockSemanticAdapter()).ask(QueryRequest(
        session_id="s", question="我喜欢什么编程语言？", reference_at=AT))
    assert answer.status == "supported" and "Python" in answer.text
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT * FROM versions").fetchall() == versions_before
        assert connection.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall() == schema_before
        assert connection.execute("SELECT content_json FROM memories").fetchone()[0] == raw


def test_recorded_adapter_replays_every_task_and_never_fills_missing_records():
    src = source("我喜欢 Python。")
    batch = MockSemanticAdapter().extract(src)  # explicitly constructed offline fixture
    proposal = batch.proposals[0]
    need = QueryNeed(mode="strict_history", valid_on=date(2026, 4, 1), known_as_of=AT)
    binding = QueryBinding()
    comparison = ComparisonResult(relation="new")
    context = AnswerContext(status="unknown", gaps=("time_not_proven",),
                            coverage=Coverage(visible_count=0, returned_count=0))
    draft = AnswerDraft(text="归档中的未知回答。")
    adapter = RecordedResponseAdapter({
        ("extract", src.source_id): batch.model_dump(mode="json"),
        ("compare", proposal.proposal_id): comparison.model_dump(mode="json"),
        ("interpret", "历史问题"): need.model_dump(mode="json"),
        ("bind", "历史问题"): binding.model_dump(mode="json"),
        ("answer", "历史问题"): draft.model_dump(mode="json"),
    })
    assert adapter.extract(src) == batch
    assert adapter.compare(proposal, ()) == comparison
    assert adapter.interpret("历史问题", reference_at=AT) == need
    assert adapter.bind("历史问题", need, ()) == binding
    assert adapter.answer("历史问题", context) == draft
    assert not isinstance(adapter, MockSemanticAdapter)
    missing = RecordedResponseAdapter()
    for task, call in (
        ("extract", lambda: missing.extract(src)),
        ("compare", lambda: missing.compare(proposal, ())),
        ("interpret", lambda: missing.interpret("我喜欢什么", reference_at=AT)),
        ("bind", lambda: missing.bind("我喜欢什么", QueryNeed(), ())),
        ("answer", lambda: missing.answer("我喜欢什么", context)),
    ):
        with pytest.raises(LookupError, match=f"recorded_response_missing:{task}"):
            call()


def test_archive_inspection_requires_original_version_and_does_not_relabel_outputs():
    from temporal_memory_next.evaluation.replay import replay

    archived = {"evidence_protocol": "next-evidence-v4", "citations": ["legacy-memory"]}
    with pytest.raises(TypeError):
        replay((archived,))
    result = replay((archived,), implementation_version="original-producer-snapshot")
    assert result.mode == "archived_output_inspection"
    assert result.implementation_version == "original-producer-snapshot"
    assert result.outputs[0] is archived
    assert archived == {"evidence_protocol": "next-evidence-v4", "citations": ["legacy-memory"]}
