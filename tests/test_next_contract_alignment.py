"""End-to-end contract checks using local responses and isolated SQLite fixtures."""

from datetime import date, datetime, timezone
import json
import sqlite3

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.memory.models import ComparisonResult
from temporal_memory_next.retrieval.contracts import Coverage, QueryBinding, QueryNeed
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
