import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Barrier

import httpx
import pytest
from pydantic import ValidationError

from temporal_memory_next.adapters.model import HttpModelTransport, ModelResponseError, RequestBudgetExceeded
from temporal_memory_next.adapters.observation import ObservationRecorder, ObservedCalls
from temporal_memory_next.application.answer import compose_answer
from temporal_memory_next.application.budget import budget_pages
from temporal_memory_next.application.contracts import EvidenceBudget, EvidencePackage
from temporal_memory_next.memory.models import MemoryContent, MemoryView, SourceMessage, SourceQuote, SourceSupport
from temporal_memory_next.retrieval.binding import select_bound
from temporal_memory_next.retrieval.contracts import CandidateSet, Coverage, QueryNeed
from temporal_memory_next.semantic.answer_size import answer_input_token_bound
from temporal_memory_next.semantic.contracts import AnswerContext
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter, _bind_handle
from temporal_memory_next.temporal.models import TimeAnnotation


class ResponseTransport:
    def __init__(self, output):
        self.output, self.requests = output, []

    def complete(self, **request):
        self.requests.append(request)
        return self.output


def source():
    return SourceMessage(source_id="s1", session_id="s", text="我喜欢吃苹果。",
                         message_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                         known_at=datetime(2026, 1, 1, tzinfo=timezone.utc))


def extraction(quote="喜欢吃苹果"):
    return {"assertions": [{"content": {"subject": "我", "relation": "喜欢吃", "object": "苹果",
            "object_type": "fruit", "modality": "preference"}, "quote": quote}]}


def test_bind_source_ids_and_exact_unicode_quote():
    adapter = RemoteSemanticAdapter(ResponseTransport(extraction()))
    proposal = adapter.extract(source()).proposals[0]
    assert proposal.source_id == "s1"
    assert proposal.evidence.start == 1
    assert source().text[proposal.evidence.start:proposal.evidence.end] == "喜欢吃苹果"
    assert proposal.content.object_type == "fruit"
    assert proposal.content.time.valid_from is None


@pytest.fixture
def live_config(tmp_path, monkeypatch):
    from scripts import run_next_api

    monkeypatch.setattr(run_next_api, "ROOT", tmp_path)
    for key in tuple(os.environ):
        if key.startswith("TEMPORAL_MEMORY_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TEMPORAL_MEMORY_QWEN_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("TEMPORAL_MEMORY_QWEN_API_KEY", "test-only")
    monkeypatch.setenv("TM_OBSERVE", "0")
    (tmp_path / ".env").write_text("TEMPORAL_MEMORY_QWEN_MODEL=workbench-fixture\n", encoding="utf-8")
    return run_next_api


@pytest.mark.parametrize(("configured", "expected"), [(None, 2), ("1", 1), ("4", 4)])
def test_live_attempt_limit_reaches_chat_and_embedding(tmp_path, monkeypatch, live_config, capsys,
                                                      configured, expected):
    if configured is not None:
        monkeypatch.setenv("TEMPORAL_MEMORY_MAX_ATTEMPTS", configured)
    monkeypatch.setenv("TEMPORAL_MEMORY_BGE_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("TEMPORAL_MEMORY_BGE_MODEL", "test-embedding")
    monkeypatch.setattr(live_config, "create_app", lambda path, **kwargs: kwargs)
    options = live_config.live_app(tmp_path / "configured", max_requests=3)
    chat = options["semantic"].transport
    embedding = options["embedding"].adapter
    assert chat.max_retries == embedding.max_retries == expected - 1
    assert chat.calls == embedding.calls == 0
    assert f"max_attempts: {expected}" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "two", ""])
def test_invalid_live_attempt_limit_fails_before_creating_transport(tmp_path, monkeypatch, live_config, value):
    monkeypatch.setenv("TEMPORAL_MEMORY_MAX_ATTEMPTS", value)
    with pytest.raises(ValueError, match="TEMPORAL_MEMORY_MAX_ATTEMPTS"):
        live_config.live_app(tmp_path / "invalid", max_requests=3)
    assert not (tmp_path / "invalid").exists()


@pytest.mark.parametrize(("mode", "size", "expected_mode", "expected_size"), [
    (None, None, "files", 65536), ("  JsOnL ", "32", "jsonl", 32), ("none", "1", "none", 1),
])
def test_live_cache_and_payload_settings(tmp_path, monkeypatch, live_config, mode, size, expected_mode, expected_size):
    from temporal_memory_next.bootstrap import live_backend_options

    if mode is not None:
        monkeypatch.setenv("TEMPORAL_MEMORY_AUDIT_PAYLOADS", mode)
        monkeypatch.setenv("TEMPORAL_MEMORY_VECTOR_CACHE_SIZE", size)
    options = live_backend_options(tmp_path / "configured", 1, env_file=tmp_path / ".env")
    assert options["vector_cache_size"] == expected_size
    transport = options["semantic"].transport
    assert transport.audit_payloads == expected_mode and transport.calls == 0


@pytest.mark.parametrize(("name", "value", "message"), [
    ("VECTOR_CACHE_SIZE", "0", "must be a positive integer."),
    ("VECTOR_CACHE_SIZE", "-1", "must be a positive integer."),
    ("VECTOR_CACHE_SIZE", "3.5", "must be a positive integer."),
    ("VECTOR_CACHE_SIZE", "", "must be a positive integer."),
    ("CANDIDATE_LIMIT", "0", "must be a positive integer."),
    ("LIST_CANDIDATE_LIMIT", "1.5", "must be a positive integer."),
    ("AUDIT_PAYLOADS", "off", "must be files, jsonl or none."),
    ("AUDIT_PAYLOADS", "  ", "must be files, jsonl or none."),
])
def test_live_storage_config_validated_before_creating_directories(tmp_path, monkeypatch, live_config,
                                                                   name, value, message):
    monkeypatch.setenv("TEMPORAL_MEMORY_" + name, value)
    with pytest.raises(ValueError) as exc:
        live_config.live_app(tmp_path / "invalid", max_requests=1)
    assert str(exc.value) == f"TEMPORAL_MEMORY_{name} {message}"
    assert not (tmp_path / "invalid").exists()


def test_live_workbench_uses_configured_model_on_manual_write_only(tmp_path, monkeypatch, capsys, live_config):
    from fastapi.testclient import TestClient

    requests = []

    def reply(transport, request):
        body = json.loads(request.content)
        requests.append((str(request.url), body["model"], body["max_tokens"]))
        return httpx.Response(200, json=completion(content=json.dumps(extraction(), ensure_ascii=False)))

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    data = tmp_path / "live"
    with TestClient(live_config.live_app(data, max_requests=1)) as client:
        health = client.get("/api/rebuild/health").json()
        assert health["semantic_mode"] == "RemoteSemanticAdapter" and health["database"] == str(data / "memory.sqlite3")
        client.post("/api/rebuild/sessions", json={"session_id": "test"}).raise_for_status()
        assert requests == []
        result = client.post("/api/rebuild/sessions/test/messages", json={"text": source().text})
        assert result.json()["result"]["status"] == "completed"
    assert requests == [("http://127.0.0.1:1/v1/chat/completions", "workbench-fixture", 4096)]
    assert "max_tokens: 4096" in capsys.readouterr().out
    monkeypatch.setenv("TEMPORAL_MEMORY_MAX_TOKENS", "2048")
    with TestClient(live_config.live_app(data, max_requests=1)) as client:
        assert client.get("/api/rebuild/sessions/test").status_code == 200
    assert "max_tokens: 2048" in capsys.readouterr().out
    assert len(list((data / "calls").iterdir())) == 2
    assert len(list((data / "calls").glob("*/001-extract.request.json"))) == 1


def test_live_query_reuses_bge_sidecar_on_restart(tmp_path, monkeypatch, capsys, live_config):
    from fastapi.testclient import TestClient
    from temporal_memory_next.bootstrap import build_backend

    data = tmp_path / "live"
    backend = build_backend(data / "memory.sqlite3")
    seed = source().model_copy(update={"text": "我喜欢 Python、Go。"})
    assert len(backend["write"].remember(seed).commits) == 2
    with (tmp_path / ".env").open("a", encoding="utf-8") as config:
        config.write("TEMPORAL_MEMORY_BGE_MODEL=BAAI/bge-m3\n")
    monkeypatch.setenv("TEMPORAL_MEMORY_BGE_BASE_URL", "http://LOCALHOST:81/")
    embedding_batches = []

    def reply(transport, request):
        body = json.loads(request.content)
        if request.url.path == "/v1/embeddings":
            assert body["model"] == "BAAI/bge-m3"
            assert request.headers["Authorization"] == "Bearer first-key"
            embedding_batches.append(body["input"])
            return httpx.Response(200, json={"data": [
                {"index": i, "embedding": [0.0, 1.0]} for i in range(len(body["input"]))]})
        assert request.url.path == "/v1/chat/completions"
        inputs = json.loads(body["messages"][1]["content"])
        if "candidates" in inputs:
            output = {"direct_version_ids": [r["version_id"] for r in inputs["candidates"]]}
        elif "context" in inputs:
            output = {"text": "你喜欢 Python 和 Go。", "version_citations": [
                r["current_version_id"] for r in inputs["context"]["facts"]]}
        else:
            output = {"relation": "喜欢", "wants_list": True}
        return httpx.Response(200, json=completion(content=json.dumps(output)))

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    for key in ("first-key", "rotated-key"):
        monkeypatch.setenv("TEMPORAL_MEMORY_BGE_API_KEY", key)
        if key == "rotated-key":
            monkeypatch.setenv("TEMPORAL_MEMORY_BGE_BASE_URL", "http://localhost:81/v1/")
        with TestClient(live_config.live_app(data, max_requests=3)) as client:
            if key == "first-key":
                client.post("/api/rebuild/sessions", json={"session_id": "s"}).raise_for_status()
            query = client.post("/api/rebuild/sessions/s/queries", json={"question": "我喜欢什么？"})
            query.raise_for_status()
            assert query.json()["result"]["status"] == "supported"
        output = capsys.readouterr().out
        assert "embedding: BAAI/bge-m3" in output and "write_compare_limit: 15" in output
    assert len(embedding_batches) == 1
    assert (data / "memory.vectors.sqlite3").is_file()
    audits = sorted((data / "calls").glob("*/embedding-calls.jsonl"))
    assert len(audits) == 2 and sorted(len(p.read_text().splitlines()) for p in audits) == [0, 1]


@pytest.mark.parametrize("disable_flag", [True, False], ids=["cli", "environment"])
def test_live_embedding_can_be_disabled(tmp_path, monkeypatch, capsys, live_config, disable_flag):
    monkeypatch.setenv("TEMPORAL_MEMORY_BGE_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("TEMPORAL_MEMORY_BGE_MODEL", "fixture")
    monkeypatch.setenv("TEMPORAL_MEMORY_WRITE_COMPARE_LIMIT", "7")
    args = ["run_next_api", "--live", "--data-dir", str(tmp_path / "live")]
    if disable_flag:
        args.append("--no-embedding")
    else:
        monkeypatch.setenv("TEMPORAL_MEMORY_DISABLE_EMBEDDING", "1")
    monkeypatch.setattr(sys, "argv", args)
    options = {}
    monkeypatch.setattr(live_config, "create_app", lambda path, **kwargs: options.update(kwargs))
    monkeypatch.setattr(live_config.uvicorn, "run", lambda app, **kwargs: None)
    live_config.main()
    assert options["embedding"] is None and options["write_compare_limit"] == 7
    assert "embedding: disabled (lexical)" in capsys.readouterr().out
    assert not (tmp_path / "live/memory.vectors.sqlite3").exists()


def test_no_embedding_cli_requires_live(monkeypatch, capsys, live_config):
    monkeypatch.setattr(sys, "argv", ["run_next_api", "--no-embedding"])
    with pytest.raises(SystemExit) as error:
        live_config.main()
    assert error.value.code == 2 and "require --live" in capsys.readouterr().err


def test_invalid_quote_is_rejected_without_repair():
    with pytest.raises(ValueError, match="extraction_quote_not_in_source"):
        RemoteSemanticAdapter(ResponseTransport(extraction("喜欢香蕉"))).extract(source())


def test_unknown_schema_field_is_not_silently_removed():
    response = extraction()
    response["assertions"][0]["content"]["invented"] = True
    with pytest.raises(ValidationError):
        RemoteSemanticAdapter(ResponseTransport(response)).extract(source())


def test_json_date_parses_without_relaxing_domain_schema():
    response = extraction()
    src = source().model_copy(update={"text": "2026-01-01至2026-02-01，我住在杭州。"})
    response["assertions"][0]["quote"] = src.text
    response["assertions"][0]["content"].update(relation="居住", object="杭州", modality="fact", time=[
        {"role": "valid_from", "value": "2026-01-01", "precision": "day", "basis": "2026-01-01"},
        {"role": "valid_to", "value": "2026-02-01", "precision": "day", "basis": "2026-02-01"},
    ])
    proposal = RemoteSemanticAdapter(ResponseTransport(response)).extract(src).proposals[0]
    assert proposal.content.time.valid_from == date(2026, 1, 1)
    assert proposal.content.time.valid_to == date(2026, 2, 1)
    assert [claim.basis for claim in proposal.content.time.claims] == ["2026-01-01", "2026-02-01"]


def test_answer_receives_read_only_context_and_explicit_version_references():
    transport = ResponseTransport({"text": "尚不知道该日住在哪里。", "version_citations": []})
    context = AnswerContext(status="unknown", gaps=("valid_end_unknown",),
                            coverage=Coverage(visible_count=0, returned_count=0))
    draft = RemoteSemanticAdapter(transport).answer("住在哪里", context)
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert inputs == {"question": "住在哪里", "context": context.model_dump(mode="json")}
    assert "citations" not in type(draft).model_fields and "status" not in type(draft).model_fields


@pytest.mark.parametrize("alias_only", [False, True])
def test_answer_budget_matches_extensions_declared_by_wrapped_adapter(tmp_path, alias_only):
    class AliasOnlyAnswer(RemoteSemanticAdapter):
        def answer(self, question, context, *, subject_aliases=()):
            return super().answer(question, context, subject_aliases=subject_aliases)

    transport = ResponseTransport({"text": "仍待确认。", "version_citations": []})
    adapter = (AliasOnlyAnswer if alias_only else RemoteSemanticAdapter)(transport)
    observed = ObservedCalls(ObservationRecorder(tmp_path / "observation"), adapter, "semantic", ("answer",))
    evidence = EvidencePackage(status="unknown", gaps=("pending_clarification_exists",),
                               coverage=Coverage(visible_count=0, returned_count=0))
    options = {"subject_aliases": ("冯浩然",), "pending_clarifications": ({"proposal_id": "p1"},)}
    page, = budget_pages("我住在哪里？", evidence, EvidenceBudget(), semantic=observed, **options)
    result = compose_answer("我住在哪里？", page, observed, **options)
    messages = transport.requests[0]["payload"]["messages"]
    inputs = json.loads(messages[1]["content"])
    assert result.answer_mode == "model" and result.status == "unknown"
    assert set(inputs) == {"question", "context", "subject_aliases"} | (set() if alias_only else {"pending_clarifications"})
    assert inputs["subject_aliases"] == {"我": ["冯浩然"]}
    if not alias_only:
        assert inputs["pending_clarifications"] == [{"proposal_id": "p1"}]
    assert page.usage.input_token_bound == 128 + sum(len(m["content"].encode("utf-8")) for m in messages)


def test_answer_shares_only_full_source_quotes_and_preserves_partial_or_unavailable_quotes():
    first = source()
    second = first.model_copy(update={"source_id": "s2", "text": "苹果来自果园。"})
    missing = first.model_copy(update={"source_id": "absent"})

    def support(src, text):
        start = src.text.index(text)
        quote = SourceQuote(source_id=src.source_id, start=start, end=start + len(text), text=text)
        return SourceSupport(source_id=src.source_id, quote=quote)

    record = MemoryView(memory_id="m", current_version_id="v", recorded_at=first.known_at,
                        content=MemoryContent(subject="我", relation="喜欢吃", object="苹果"),
                        direct_support=(support(first, first.text), support(second, "果园"),
                                        support(missing, missing.text), SourceSupport(source_id="legacy")))
    witness = record.model_copy(update={"memory_id": "w", "current_version_id": "vw",
                                        "direct_support": (support(second, second.text),)})
    context = AnswerContext(status="partial", facts=(record,), witnesses=(witness,),
                            coverage=Coverage(visible_count=2, returned_count=2))
    original = context.model_dump(mode="json")
    sources = (second, first, first)
    transport = ResponseTransport({"text": "你喜欢苹果。", "version_citations": ["v"]})
    adapter = RemoteSemanticAdapter(transport)
    adapter.answer("我喜欢吃什么", context, sources=sources)
    messages = transport.requests[0]["payload"]["messages"]
    payload = json.loads(messages[1]["content"])
    assert payload["sources"] == [
        {"source_id": s.source_id, "text": s.text, "message_at": s.message_at.isoformat(),
         "known_at": s.known_at.isoformat()} for s in (first, second)]
    quotes = [s["quote"] for s in payload["context"]["facts"][0]["direct_support"]]
    assert quotes[0] == {"source_id": "s1", "start": 0, "end": len(first.text)}
    assert quotes[1]["text"] == "果园" and quotes[2]["text"] == missing.text and quotes[3] is None
    assert payload["context"]["witnesses"][0]["direct_support"][0]["quote"] == {
        "source_id": "s2", "start": 0, "end": len(second.text)}
    assert context.model_dump(mode="json") == original
    expected_bound = sum(len(m["content"].encode("utf-8")) for m in messages) + 128
    assert answer_input_token_bound("我喜欢吃什么", context, adapter.protocol,
                                    adapter.prompt_version, sources=sources) == expected_bound


def test_bind_source_body_limit_keeps_timestamps_and_filters_unreferenced_sources():
    now = source().message_at
    sources = tuple(source().model_copy(update={"source_id": sid, "text": text}) for sid, text in (
        ("a", "长" * 24_001), ("b", "甲" * 23_999), ("c", "乙"), ("d", "丙"),
        ("unreferenced", "无关")))
    records = tuple(MemoryView(memory_id=s.source_id, current_version_id="v" + s.source_id, recorded_at=now,
                               content=MemoryContent(subject="我", relation="记录", object=s.source_id),
                               source_ids=(s.source_id,)) for s in sources[:-1])
    transport = ResponseTransport({"direct_version_ids": ["vc"]})
    adapter = RemoteSemanticAdapter(transport)
    need = QueryNeed()
    assert adapter.bind("有哪些？", need, records).direct_version_ids == ("vc",)
    adapter.bind("有哪些？", need, records, sources=(*reversed(sources), sources[1]))
    plain, enriched = [json.loads(r["payload"]["messages"][1]["content"]) for r in transport.requests]
    used = set()
    expected_handles = []
    for r in records:
        h = _bind_handle(r.current_version_id, used)
        used.add(h)
        expected_handles.append(h)
    assert all(h.startswith("c_") and h[2:].isalpha() and h[2:].islower() for h in expected_handles)
    assert plain == {"question": "有哪些？", "need": need.model_dump(mode="json"), "candidates": [
        {"version_id": h, "content": {"subject": "我", "relation": "记录", "object": r.memory_id}}
        for h, r in zip(expected_handles, records)]}
    assert [row["source_ids"] for row in enriched["candidates"]] == [["a"], ["b"], ["c"], ["d"]]
    assert enriched["sources"] == [
        {"source_id": "a", "message_at": now.isoformat()},
        {"source_id": "b", "message_at": now.isoformat(), "text": sources[1].text},
        {"source_id": "c", "message_at": now.isoformat(), "text": "乙"},
        {"source_id": "d", "message_at": now.isoformat()},
    ]


def test_bind_allocates_source_text_in_candidate_relevance_order():
    note = source().model_copy(update={"source_id": "note-9", "text": "记" * 20_000})
    calendar = source().model_copy(update={"source_id": "calendar-0", "text": "历" * 20_000})
    records = tuple(
        MemoryView(memory_id=s.source_id, current_version_id="v-" + s.source_id, recorded_at=s.message_at,
                   content=MemoryContent(subject="我", relation="记录", object=s.source_id), source_ids=(s.source_id,))
        for s in (note, calendar)
    )
    transport = ResponseTransport({"direct_version_ids": [records[0].current_version_id]})
    RemoteSemanticAdapter(transport).bind("记录了什么？", QueryNeed(), records, sources=(calendar, note))
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert inputs["sources"] == [
        {"source_id": "note-9", "message_at": note.message_at.isoformat(), "text": note.text},
        {"source_id": "calendar-0", "message_at": calendar.message_at.isoformat()},
    ]


@pytest.mark.parametrize(("relation", "alias_relation", "aliases", "skip_alias_sources"), [
    ("课程", "self_alias", ("冯浩然",), True),
    ("课程", "姓名", ("冯浩然",), True),
    ("self_alias", "self_alias", ("冯浩然",), False),
    ("姓名", "姓名", ("冯浩然",), False),
    ("课程", "self_alias", (), False),
    ("课程", "姓名", (), False),
])
def test_bind_rotates_candidate_sources_before_allocating_text(relation, alias_relation, aliases, skip_alias_sources):
    now = source().message_at
    alias_ids = tuple(f"name-{i}" for i in range(101))
    regular_ids = ("first", "second", "detail", "shared")
    sources = tuple(source().model_copy(update={"source_id": sid, "text": "原" * 8000})
                    for sid in (*alias_ids, *regular_ids))

    def view(mid, rel, obj, ids):
        return MemoryView(memory_id=mid, current_version_id=f"v-{mid}", recorded_at=now,
                          content=MemoryContent(subject="我", relation=rel, object=obj),
                          direct_support=tuple(SourceSupport(source_id=sid) for sid in ids))

    candidates = (view("name", alias_relation, "冯浩然", (*alias_ids, "shared")),
                  view("course-a", "课程", "course-a", ("missing", "first", "detail", "shared")),
                  view("course-b", "课程", "course-b", ("second", "shared")))
    used = set()
    handles = []
    for record in candidates:
        handle = _bind_handle(record.current_version_id, used)
        used.add(handle)
        handles.append(handle)
    transport = ResponseTransport({"direct_version_ids": [handles[1]]})
    adapter = RemoteSemanticAdapter(transport)
    binding = adapter.bind("查询", QueryNeed(relation=relation), candidates, sources=sources, subject_aliases=aliases)
    assert binding.direct_version_ids == ("v-course-a",)
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    rows = inputs["sources"]
    assert [row["version_id"] for row in inputs["candidates"]] == handles
    alias_row = inputs["candidates"][0]
    if skip_alias_sources:
        assert "source_ids" not in alias_row
        adapter.bind("查询", QueryNeed(relation=relation), candidates[:1], sources=sources, subject_aliases=aliases)
        alias_only = json.loads(transport.requests[-1]["payload"]["messages"][1]["content"])
        assert "sources" not in alias_only
        expected = list(regular_ids)
    else:
        assert alias_row["source_ids"] == [*alias_ids, "shared"]
        expected = [alias_ids[0], "first", "second", alias_ids[1], "detail", "shared", *alias_ids[2:]]
    assert [row["source_id"] for row in rows] == expected
    assert [row["source_id"] for row in rows if "text" in row] == expected[:3]
    assert all(row["message_at"] == now.isoformat() for row in rows)
    assert sum(len(row.get("text", "")) for row in rows) == 24_000


def bind_candidate(mid, vid):
    return MemoryView(memory_id=mid, current_version_id=vid, recorded_at=source().message_at,
                      content=MemoryContent(subject="我", relation="记录", object=mid))


def test_bind_resolves_direct_and_path_handles_once_in_reply_order():
    first_handle = _bind_handle("v-home", set())
    second_handle = _bind_handle("v-office", {first_handle})
    for version_ids in (("v-home", "v-office"), (second_handle, first_handle)):
        records = tuple(bind_candidate(f"m{i}", vid) for i, vid in enumerate(version_ids))
        used = set()
        handles = []
        for record in records:
            h = _bind_handle(record.current_version_id, used)
            used.add(h)
            handles.append(h)
        assert all(h.startswith("c_") and h[2:].isalpha() and h[2:].islower() for h in handles)
        transport = ResponseTransport({"direct_version_ids": [handles[1], handles[0]],
                                       "paths": [{"start": "甲", "target": "乙", "version_ids": [handles[0], handles[1]]}],
                                       "gaps": ["缺少另一条记录"]})
        binding = RemoteSemanticAdapter(transport).bind("查询", QueryNeed(), records)
        assert binding.direct_version_ids == version_ids[::-1]
        assert binding.paths[0].version_ids == version_ids
        assert (binding.paths[0].start, binding.paths[0].target) == ("甲", "乙")
        assert binding.gaps == ("缺少另一条记录",)


def test_bind_handle_generator_avoids_digits_and_resolves_collisions():
    used = set()
    handles = []
    for i in range(120):
        h = _bind_handle(f"version_{i:024x}", used)
        assert h not in used and h.startswith("c_") and h[2:].isalpha() and h[2:].islower()
        used.add(h)
        handles.append(h)
    # Occupy each prefix through ten letters, then enough suffixes to require two letters.
    vid = "version_000000000000000000000000"
    occupied = set()
    for width in (*range(4, 11), *([11] * 23), 12):
        handle = _bind_handle(vid, occupied)
        assert len(handle[2:]) == width and set(handle[2:]) <= set("abcdefghjkmnpqrstuvwxyz")
        assert handle not in occupied and _bind_handle(vid, occupied) == handle
        occupied.add(handle)


@pytest.mark.parametrize("collision_kind", ["source", "raw_version"])
def test_bind_reserves_identifiers_of_later_candidates(collision_kind):
    first = bind_candidate("a", "v-first")
    collision = _bind_handle(first.current_version_id, set())
    sid = collision if collision_kind == "source" else "s-second"
    vid = collision if collision_kind == "raw_version" else "v-second"
    second = bind_candidate("b", vid).model_copy(update={"source_ids": (sid,)})
    records = (first, second)
    transport = ResponseTransport({"direct_version_ids": [collision]})
    binding = RemoteSemanticAdapter(transport).bind(
        "查询", QueryNeed(), records, sources=(source().model_copy(update={"source_id": sid}),))
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert all(row["version_id"] != collision for row in inputs["candidates"])
    assert binding.direct_version_ids == (collision,)
    pool = CandidateSet(candidates=records, coverage=Coverage(visible_count=2, returned_count=2))
    if collision_kind == "source":
        with pytest.raises(ValueError, match="^binding_outside_candidates$"):
            select_bound(binding, pool)
    else:
        assert select_bound(binding, pool).candidates == (second,)


@pytest.mark.parametrize("unknown", ["c76", "c999", "c_zzzz", "version_123", "absent-version"])
@pytest.mark.parametrize("in_path", [False, True])
def test_bind_unknown_reference_reaches_candidate_membership_check(unknown, in_path):
    records = (bind_candidate("m", "version-real"),)
    handle = _bind_handle("version-real", set())
    output = ({"paths": [{"start": "甲", "target": "乙", "version_ids": [handle, unknown]}]} if in_path
              else {"direct_version_ids": [handle, unknown]})
    binding = RemoteSemanticAdapter(ResponseTransport(output)).bind("查询", QueryNeed(), records)
    ids = binding.paths[0].version_ids if in_path else binding.direct_version_ids
    assert ids == ("version-real", unknown)
    pool = CandidateSet(candidates=records, coverage=Coverage(visible_count=1, returned_count=1))
    with pytest.raises(ValueError, match="^binding_outside_candidates$"):
        select_bound(binding, pool)


def test_recorded_v3_bind_and_compare_keep_original_ids_and_full_content():
    from temporal_memory_next.evaluation.recorded_v3 import RecordedV3SemanticAdapter

    record = bind_candidate("m", "v-original")
    proposal = RemoteSemanticAdapter(ResponseTransport(extraction())).extract(source()).proposals[0]
    adapter = RecordedV3SemanticAdapter({"bind": {"direct_version_ids": ["v-original"]}, "compare": {}},
                                        bundle=Path(__file__).resolve().parents[1] / "docs/contracts/v1.1.0")
    assert adapter.bind("查记录", QueryNeed(), (record,)).direct_version_ids == ("v-original",)
    adapter.compare(proposal, (record,))
    bind, compare = [json.loads(r["payload"]["messages"][1]["content"]) for r in adapter.requests]
    assert bind["candidates"] == [{"version_id": "v-original", "content": record.content.model_dump(mode="json")}]
    assert compare["proposal"] == {"content": proposal.content.model_dump(mode="json"), "raw_text": source().text,
                                   "quote": proposal.evidence.text, "explicit_intent": None, "target_memory_id": None}
    assert compare["candidates"] == [{"memory_id": "m", "content": record.content.model_dump(mode="json")}]


def test_recorded_v3_bind_retains_legacy_alias_source_order():
    from temporal_memory_next.evaluation.recorded_v3 import RecordedV3SemanticAdapter

    rows = tuple(MemoryView(memory_id=sid, current_version_id="v-" + sid, recorded_at=source().message_at,
                            content=MemoryContent(subject="我", relation=rel, object="冯浩然"), source_ids=(sid,))
                 for sid, rel in (("formal", "self_alias"), ("name", "姓名"), ("course", "课程")))
    sources = tuple(source().model_copy(update={"source_id": row.memory_id}) for row in rows)
    adapter = RecordedV3SemanticAdapter({"bind": {"direct_version_ids": ["v-name"]}},
                                        bundle=Path(__file__).resolve().parents[1] / "docs/contracts/v1.1.0")
    for relation in ("课程", "姓名"):
        result = adapter.bind("查询", QueryNeed(relation=relation), rows, sources=sources, subject_aliases=("冯浩然",))
        inputs = json.loads(adapter.requests[-1]["payload"]["messages"][1]["content"])
        assert [entry["source_id"] for entry in inputs["sources"]] == ["name", "course", "formal"]
        assert [row["source_ids"] for row in inputs["candidates"]] == [["formal"], ["name"], ["course"]]
        assert result.direct_version_ids == ("v-name",)


def test_old_quote_still_rejected_when_present_in_recent_context():
    current = source()
    previous = current.model_copy(update={"source_id": "earlier", "text": "我喜欢香蕉。"})
    transport = ResponseTransport(extraction("喜欢香蕉"))
    with pytest.raises(ValueError, match="extraction_quote_not_in_source"):
        RemoteSemanticAdapter(transport).extract(current, context_sources=(previous,))
    payload = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert payload == {"text": current.text, "message_at": current.message_at.isoformat(), "recent_context": [
        {"source_id": previous.source_id, "message_at": previous.message_at.isoformat(), "text": previous.text}]}


def test_interpret_passes_reference_clock_without_database_or_gold():
    transport = ResponseTransport({"subject": "我", "relation": "喜欢", "wants_list": True})
    result = RemoteSemanticAdapter(transport).interpret("我喜欢什么", reference_at=source().message_at)
    assert result.wants_list
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert set(inputs) == {"question", "reference_at"}


def test_interpret_removes_only_empty_context_values_without_mutating_transport_response():
    context = {"project": "北斗工程", "person": None, "activity": "", "place": " \t "}
    raw = {"context": dict(context)}
    need = RemoteSemanticAdapter(ResponseTransport(raw)).interpret("北斗工程的进度如何？", reference_at=source().message_at)
    assert need.context == (("project", "北斗工程"),)
    assert raw["context"] == context


@pytest.mark.parametrize("context", [None, [], {"project": 123}, {"project": False}])
def test_interpret_rejects_invalid_context_types(context):
    with pytest.raises(ValidationError, match="context"):
        RemoteSemanticAdapter(ResponseTransport({"context": context})).interpret("查询项目", reference_at=source().message_at)


def test_extract_still_rejects_null_context():
    raw = extraction()
    raw["assertions"][0]["content"]["context"] = None
    with pytest.raises(ValidationError, match="context"):
        RemoteSemanticAdapter(ResponseTransport(raw)).extract(source())


def timed_extraction(text, claims):
    src = source().model_copy(update={"text": text})
    response = extraction(quote=text)
    response["assertions"][0]["content"].update(
        subject="我", relation="居住", object="杭州", object_type="city", modality="fact", time=claims)
    return RemoteSemanticAdapter(ResponseTransport(response)).extract(src).proposals[0].content.time


@pytest.mark.parametrize("precision,value,field", [
    ("day", "2026-04-01", "observed_on"),
    ("instant", "2026-04-01T08:30:00+08:00", "observed_at"),
])
def test_observation_preserves_precision_without_inventing_validity(precision, value, field):
    time = timed_extraction(f"{value}，我住在杭州。", [
        {"role": "observed", "value": value, "precision": precision, "basis": value},
    ])
    assert getattr(time, field).isoformat() == value
    assert time.valid_from is time.valid_to is None
    if precision == "day":
        assert time.observed_at is None
    else:
        assert time.observed_on is None and time.observed_at.utcoffset() is not None


def test_relative_observation_is_resolved_only_using_the_reference_clock():
    time = timed_extraction("昨天我住在杭州。", [
        {"role": "observed", "value": "2025-12-31", "precision": "day", "basis": "昨天"},
    ])
    assert time.observed_on == date(2025, 12, 31)
    assert time.valid_from is None and time.claims[0].basis == "昨天"


@pytest.mark.parametrize("claim,error", [
    ({"role": "valid_from", "value": "2026-01-01", "precision": "day", "basis": "2026-04-01"}, "time_value_basis_mismatch"),
    ({"role": "valid_from", "value": "2026-01-02", "precision": "day", "basis": "2026-01-02"}, "time_basis_not_in_source"),
    ({"role": "valid_from", "value": "2026-04-01T00:00:00Z", "precision": "instant", "basis": "2026-04-01"}, "valid_boundary_requires_day_precision"),
    ({"role": "observed", "value": "2026-04-01T00:00:00", "precision": "instant", "basis": "2026-04-01"}, "time_instant_requires_timezone"),
])
def test_time_proposals_reject_missing_basis_false_precision_and_clock_as_validity(claim, error):
    with pytest.raises(ValueError, match=error):
        timed_extraction("2026-04-01，我住在杭州。", [claim])


@pytest.mark.parametrize("wording,precision", [("2026年4月", "month"), ("大约上旬", "unknown")])
def test_unsupported_time_expression_is_retained_without_a_validity_interval(wording, precision):
    time = timed_extraction(f"{wording}我住在杭州。", [
        {"role": "valid_from", "value": wording, "precision": precision, "basis": wording},
    ])
    assert time.valid_from is time.valid_to is time.observed_at is time.observed_on is None
    assert time.expression == wording and time.uncertainty == "unknown_boundary"
    assert time.claims[0].value == wording


def test_old_time_annotation_json_remains_readable_without_rewriting_precision():
    old = TimeAnnotation.model_validate_json(
        '{"observed_at":"2026-04-01T10:00:00","valid_from":null,"valid_to":null,'
        '"expression":"historical payload","uncertainty":"unknown_boundary"}')
    assert old.observed_at == datetime(2026, 4, 1, 10)
    assert old.observed_on is None and old.claims == ()


def test_target_month_cannot_be_expanded_to_invented_day_boundaries():
    text = "我计划2026年12月搬到北京。"
    response = extraction(quote=text)
    response["assertions"][0]["content"].update(modality="plan", target_time={
        "expression": "2026年12月", "earliest": "2026-12-01", "latest": "2026-12-31",
    })
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        RemoteSemanticAdapter(ResponseTransport(response)).extract(source().model_copy(update={"text": text}))


def test_duplicate_time_role_and_reversed_interval_are_rejected():
    first = {"role": "valid_from", "value": "2026-04-01", "precision": "day", "basis": "2026-04-01"}
    with pytest.raises(ValueError, match="duplicate_time_role"):
        timed_extraction("2026-04-01在杭州。", [first, first])
    second = {"role": "valid_to", "value": "2026-03-01", "precision": "day", "basis": "2026-03-01"}
    with pytest.raises(ValueError, match="valid_time_reversed"):
        timed_extraction("2026-04-01至2026-03-01在杭州。", [first, second])


def test_query_time_is_typed_before_leaving_semantic_boundary():
    adapter = RemoteSemanticAdapter(ResponseTransport({"mode": "strict_history", "valid_on": "2026-04-01",
                                                       "known_as_of": "2026-05-01T12:00:00+08:00"}))
    need = adapter.interpret("查询历史", reference_at=source().message_at)
    assert need.valid_on == date(2026, 4, 1)
    assert need.known_as_of == datetime.fromisoformat("2026-05-01T12:00:00+08:00")
    assert need.clarification_gaps == ()


@pytest.mark.parametrize("response,gap", [
    ({"mode": "strict_history"}, "strict_history_requires_valid_on"),
    ({"mode": "strict_history", "valid_on": "2026年4月"}, "valid_on_requires_exact_day"),
    ({"known_as_of": "2026-04-01"}, "known_as_of_requires_aware_instant"),
    ({"known_as_of": "not-a-date"}, "known_as_of_requires_aware_instant"),
])
def test_unresolved_query_time_requests_clarification_instead_of_guessing(response, gap):
    need = RemoteSemanticAdapter(ResponseTransport(response)).interpret("查询历史", reference_at=source().message_at)
    assert need.clarification_gaps == (gap,)
    assert need.valid_on is None and need.known_as_of is None
    assert need.mode == response.get("mode", "latest_known")


def test_query_day_is_not_silently_discarded_by_latest_known_mode():
    adapter = RemoteSemanticAdapter(ResponseTransport({"mode": "latest_known", "valid_on": "2026-04-01"}))
    need = adapter.interpret("查询历史", reference_at=source().message_at)
    assert need.valid_on == date(2026, 4, 1)
    assert need.mode == "latest_known"
    assert need.clarification_gaps == ("valid_on_requires_strict_history",)


def test_comparison_cannot_supply_a_second_update_intent():
    from temporal_memory_next.memory.models import ComparisonResult

    with pytest.raises(ValidationError, match="intent"):
        ComparisonResult.model_validate_json('{"relation":"contradictory","intent":"correct"}')
    transport = ResponseTransport({"relation": "new"})
    proposal = RemoteSemanticAdapter(ResponseTransport(extraction())).extract(source()).proposals[0]
    RemoteSemanticAdapter(transport).compare(proposal, ())
    schema_text = transport.requests[0]["payload"]["messages"][0]["content"]
    assert "next-semantic-v4" in schema_text
    assert "intent" not in json.loads(schema_text.rsplit("\n", 1)[1])["properties"]


def transport(tmp_path, handler, **kwargs):
    return HttpModelTransport(base_url="https://example.invalid/v1", model="fixture", api_key="secret-fixture",
                              audit_dir=tmp_path / "calls", max_requests=kwargs.pop("max_requests", 1),
                              max_tokens=4096, client=httpx.Client(transport=httpx.MockTransport(handler)), **kwargs)


def completion(finish="stop", content='{"ok":true}'):
    return {"choices": [{"finish_reason": finish, "message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}}


PAYLOAD = {"messages": [{"role": "user", "content": "test"}]}


def test_transport_audits_usage_without_secret_and_enforces_budget(tmp_path):
    adapter = transport(tmp_path, lambda r: httpx.Response(200, json=completion()))
    assert adapter.complete(task="extract", payload=PAYLOAD) == {"ok": True}
    with pytest.raises(RequestBudgetExceeded):
        adapter.complete(task="extract", payload=PAYLOAD)
    rows = [json.loads(line) for line in (tmp_path / "calls/calls.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["usage"]["prompt_tokens"] == 10
    assert all("secret-fixture" not in p.read_text() for p in (tmp_path / "calls").iterdir())


@pytest.mark.parametrize("mode", ["jsonl", "none"])
def test_compact_payload_audit_preserves_attempt_metrics_and_redacts_payloads(tmp_path, mode):
    payload = {"messages": ({"role": "user", "content": "消息\nsecret-fixture"},)}
    reply = completion(content='{"echo":"secret-fixture"}') | {"model": "fixture"}
    ledger = tmp_path / "calls/payloads.jsonl"

    def handler(request):
        assert json.loads(request.content)["messages"] == list(payload["messages"])
        if mode == "jsonl":
            reserved = json.loads(ledger.read_text(encoding="utf-8"))
            assert reserved == {"sequence": 1, "kind": "request", "task": "bind", "body":
                                json.loads(request.content.replace(b"secret-fixture", b"[REDACTED]"))}
        else:
            assert not ledger.exists()
        return httpx.Response(200, json=reply)

    adapter = transport(tmp_path, handler, audit_payloads=mode)
    assert adapter.complete(task="bind", payload=payload) == {"echo": "secret-fixture"}
    expected_files = {"calls.jsonl", "payloads.jsonl"} if mode == "jsonl" else {"calls.jsonl"}
    assert {p.name for p in adapter.audit_dir.iterdir()} == expected_files
    receipt, = model_audit(adapter)
    assert receipt["usage"] == reply["usage"] and receipt["latency_seconds"] >= 0
    assert (receipt["sequence"], receipt["retry_count"], receipt["http_status"], receipt["served_model"],
            receipt["model_mismatch"], receipt["error_category"]) == (1, 0, 200, "fixture", False, None)
    if mode == "jsonl":
        request_row, response_row = map(json.loads, ledger.read_text(encoding="utf-8").splitlines())
        assert request_row["kind"] == "request"
        safe_reply = httpx.Response(200, json=reply).text.replace("secret-fixture", "[REDACTED]")
        assert response_row == {"sequence": 1, "task": "bind", "kind": "response", "http_status": 200,
                                "body": safe_reply}
    assert all(b"secret-fixture" not in p.read_bytes() for p in adapter.audit_dir.iterdir())


def test_jsonl_logs_only_received_responses_across_retries(tmp_path):
    def handler(request):
        if adapter.calls == 1:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(400, content=b"secret-fixture\xff")

    adapter = transport(tmp_path, handler, audit_payloads="jsonl", max_requests=2, max_retries=1, sleep=lambda _: None)
    with pytest.raises(ModelResponseError, match="model_http_400"):
        adapter.complete(task="bind", payload=PAYLOAD)
    rows = list(map(json.loads, (adapter.audit_dir / "payloads.jsonl").read_text(encoding="utf-8").splitlines()))
    assert [(r["sequence"], r["kind"]) for r in rows] == [(1, "request"), (2, "request"), (2, "response")]
    assert rows[-1]["body"] == "[REDACTED]\ufffd" and rows[-1]["http_status"] == 400
    assert [r["http_status"] for r in model_audit(adapter)] == [None, 400]


def test_concurrent_jsonl_payloads_pair_each_request_with_its_own_response(tmp_path):
    count = 4
    ready = Barrier(count)

    def handler(request):
        ready.wait(timeout=5)
        label = json.loads(request.content)["messages"][0]["content"]
        return httpx.Response(200, json=completion(content=json.dumps({"label": label})))

    adapter = transport(tmp_path, handler, audit_payloads="jsonl", max_requests=count)
    labels = ["extract", "bind", "compare", "answer"]
    with ThreadPoolExecutor(count) as workers:
        calls = [workers.submit(adapter.complete, task=label, payload={"messages": [{"role": "user", "content": label}]})
                 for label in labels]
        assert [call.result()["label"] for call in calls] == labels
    rows = list(map(json.loads, (adapter.audit_dir / "payloads.jsonl").read_text(encoding="utf-8").splitlines()))
    assert len(rows) == 2 * count
    for receipt in model_audit(adapter):
        req, res = [row for row in rows if row["sequence"] == receipt["sequence"]]
        assert (req["kind"], res["kind"]) == ("request", "response")
        assert req["task"] == res["task"] == receipt["task"]
        reply = json.loads(res["body"])["choices"][0]["message"]["content"]
        assert json.loads(reply)["label"] == req["body"]["messages"][0]["content"] == req["task"]


def test_invalid_payload_audit_mode_rejected_before_directory_creation(tmp_path):
    with pytest.raises(ValueError, match="^invalid_audit_payloads_mode$"):
        transport(tmp_path, None, audit_payloads="invalid")
    assert not (tmp_path / "calls").exists()


def test_served_model_drift_audited_per_call_and_warned_once_per_transport(tmp_path, capsys):
    for directory in (tmp_path / "first", tmp_path / "second"):
        replies = iter([{}, {"model": ""}, {"model": "fixture"}, {"model": "gateway-v2"}, {"model": "gateway-v3"}])
        adapter = transport(directory, lambda r: httpx.Response(200, json=completion() | next(replies)), max_requests=5)
        for _ in range(5):
            assert adapter.complete(task="extract", payload=PAYLOAD) == {"ok": True}

        rows = [json.loads(line) for line in (adapter.audit_dir / "calls.jsonl").read_text().splitlines()]
        assert [row["model_mismatch"] for row in rows] == [False, False, False, True, True]
        assert [row["served_model"] for row in rows] == [None, "", "fixture", "gateway-v2", "gateway-v3"]
        assert capsys.readouterr().err.splitlines() == [
            "Warning: model mismatch, requested 'fixture', gateway served 'gateway-v2'."
        ]


@pytest.mark.parametrize("response,error", [
    (httpx.Response(503, json={"error": "busy"}), ModelResponseError),
    (httpx.Response(200, json=completion("length")), ModelResponseError),
    (httpx.Response(200, json=completion(content="not-json")), json.JSONDecodeError),
    (httpx.Response(200, json=completion(content="[]")), ModelResponseError),
])
def test_failed_request_has_no_automatic_retry(tmp_path, response, error):
    seen = []
    def handler(request):
        seen.append(request)
        return response
    adapter = transport(tmp_path, handler)
    with pytest.raises(error):
        adapter.complete(task="extract", payload=PAYLOAD)
    assert len(seen) == 1
    assert json.loads((tmp_path / "calls/calls.jsonl").read_text())["status"] == "error"


def test_timeout_is_distinct_and_audited(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("fixture", request=request)
    adapter = transport(tmp_path, handler)
    with pytest.raises(TimeoutError, match="model_request_timeout"):
        adapter.complete(task="answer", payload=PAYLOAD)
    assert json.loads((tmp_path / "calls/calls.jsonl").read_text())["error_type"] == "ReadTimeout"


def model_audit(adapter):
    return [json.loads(line) for line in (adapter.audit_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("fault", [
    408, 429, 502, 503, 504, 520, 552, 599, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadTimeout,
])
def test_transient_model_faults_retry_with_one_receipt_per_attempt(tmp_path, fault):
    seen, delays = [], []

    def handler(request):
        seen.append(request.content)
        if len(seen) == 1:
            if isinstance(fault, int):
                return httpx.Response(fault, text="transient")
            raise fault("fixture", request=request)
        return httpx.Response(200, json=completion())

    adapter = transport(tmp_path, handler, max_requests=3, max_retries=2, retry_backoff_seconds=0.25, sleep=delays.append)
    assert adapter.complete(task="answer", payload=PAYLOAD) == {"ok": True}
    assert seen[0] == seen[1] and len(seen) == adapter.calls == 2
    assert delays == [0.25]
    assert [(r["sequence"], r["retry_count"], r["status"]) for r in model_audit(adapter)] == [
        (1, 0, "error"), (2, 1, "ok")]
    assert len(list(adapter.audit_dir.glob("*.request.json"))) == 2


@pytest.mark.parametrize("status, retries", [(552, True), (501, False)])
def test_model_body_read_failure_respects_received_status(tmp_path, status, retries):
    def broken_body():
        yield b"partial"
        raise httpx.ReadError("interrupted body")

    replies = iter([httpx.Response(status, content=broken_body()), httpx.Response(200, json=completion())])
    delays = []
    model = transport(tmp_path, lambda _: next(replies), max_requests=2, max_retries=1, sleep=delays.append)
    if retries:
        assert model.complete(task="answer", payload=PAYLOAD) == {"ok": True}
    else:
        with pytest.raises(httpx.ReadError):
            model.complete(task="answer", payload=PAYLOAD)
    assert delays == ([1.0] if retries else [])
    assert [(r["http_status"], r["retry_count"]) for r in model_audit(model)] == (
        [(status, 0), (200, 1)] if retries else [(status, 0)])


@pytest.mark.parametrize("response,error", [
    (httpx.Response(307, headers={"Location": "https://unused.invalid/"}), ModelResponseError),
    (httpx.Response(400), ModelResponseError),
    (httpx.Response(500), ModelResponseError),
    (httpx.Response(501), ModelResponseError),
    (httpx.Response(200, json=completion("length")), ModelResponseError),
    (httpx.Response(200, text="{"), json.JSONDecodeError),
    (httpx.Response(200, json=completion(content="not-json")), json.JSONDecodeError),
    (httpx.Response(200, json={}), KeyError),
])
def test_permanent_model_faults_consume_only_one_slot_even_with_retries(tmp_path, response, error):
    delays = []
    adapter = transport(tmp_path, lambda _: response, max_requests=3, max_retries=2, sleep=delays.append)
    with pytest.raises(error):
        adapter.complete(task="answer", payload=PAYLOAD)
    assert adapter.calls == 1 and delays == []
    assert [row["retry_count"] for row in model_audit(adapter)] == [0]


def test_model_budget_preserves_last_transport_error_and_caps_backoff(tmp_path):
    delays = []
    replies = iter([502, 504, 503])
    model = transport(tmp_path, lambda _: httpx.Response(next(replies)), max_requests=3, max_retries=5,
                      retry_backoff_seconds=6, sleep=delays.append)
    with pytest.raises(ModelResponseError, match="model_http_503"):
        model.complete(task="bind", payload=PAYLOAD)
    assert delays == [6, 10] and model.calls == 3
    assert [r["retry_count"] for r in model_audit(model)] == [0, 1, 2]
    with pytest.raises(RequestBudgetExceeded):
        model.complete(task="bind", payload=PAYLOAD)
    assert len(model_audit(model)) == 3


def test_model_budget_taken_during_backoff_preserves_original_failure(tmp_path):
    def handler(req):
        if json.loads(req.content)["messages"] == PAYLOAD["messages"]:
            raise httpx.ReadTimeout("test", request=req)
        return httpx.Response(200, json=completion())

    def competing_call(delay):
        assert model.complete(task="compare", payload={"messages": []}) == {"ok": True}

    model = transport(tmp_path, handler, max_requests=2, max_retries=2, sleep=competing_call)
    with pytest.raises(TimeoutError, match="model_request_timeout: read_timeout"):
        model.complete(task="bind", payload=PAYLOAD)
    assert model.calls == 2 and [r["task"] for r in model_audit(model)] == ["bind", "compare"]


def test_retry_limit_stops_persistent_fault_before_budget_is_spent(tmp_path):
    delays = []
    model = transport(tmp_path, lambda _: httpx.Response(503), max_requests=9, max_retries=2,
                      retry_backoff_seconds=0.5, sleep=delays.append)
    with pytest.raises(ModelResponseError, match="model_http_503"):
        model.complete(task="bind", payload=PAYLOAD)
    assert delays == [0.5, 1.0] and model.calls == 3
    assert [r["retry_count"] for r in model_audit(model)] == [0, 1, 2]


@pytest.mark.parametrize("invalid", [
    {"max_retries": True}, {"max_retries": 1.5}, {"max_retries": -1},
    {"retry_backoff_seconds": float("nan")}, {"retry_backoff_seconds": float("inf")},
    {"retry_backoff_seconds": -1}, {"retry_backoff_seconds": False},
])
def test_model_invalid_retry_settings_checked_before_audit_creation(tmp_path, invalid):
    with pytest.raises(ValueError):
        transport(tmp_path, None, **invalid)
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("limits", [None, (12, 36)])
def test_live_candidate_limits(tmp_path, monkeypatch, live_config, limits):
    from temporal_memory_next.bootstrap import live_backend_options

    if limits:
        monkeypatch.setenv("TEMPORAL_MEMORY_CANDIDATE_LIMIT", str(limits[0]))
        monkeypatch.setenv("TEMPORAL_MEMORY_LIST_CANDIDATE_LIMIT", str(limits[1]))
    options = live_backend_options(tmp_path / "live", 1, env_file=tmp_path / ".env")
    assert (options["candidate_limit"], options["list_candidate_limit"]) == (limits or (50, 80))
    assert options["semantic"].transport.calls == 0


def test_compact_content_preserves_semantics_and_prunes_nested_defaults():
    from temporal_memory_next.memory.conditions import Conditional, ConditionProposition, Unconditional
    from temporal_memory_next.semantic.answer_size import compact_content
    from temporal_memory_next.temporal.models import TargetTime, TimeClaim

    triple = {"subject": "我", "relation": "参加", "object": "课程"}
    plain = MemoryContent(**triple)
    assert compact_content(plain) == triple
    assert compact_content(plain, keep_modality_polarity=True) == {**triple, "modality": "fact", "polarity": "affirmed"}
    premise = ConditionProposition(subject="老师", predicate="出席", polarity="affirmed")
    for condition, expected in [
        ("有空", "有空"),
        (Unconditional(state="unconditional", basis="无论如何"), {"state": "unconditional", "basis": "无论如何"}),
        (Conditional(state="conditional", basis="有空"), {"state": "conditional", "basis": "有空"}),
        (Conditional(state="conditional", basis="如果老师出席", proposition=premise),
         {"state": "conditional", "basis": "如果老师出席",
          "proposition": {"subject": "老师", "predicate": "出席", "polarity": "affirmed"}}),
    ]:
        assert compact_content(MemoryContent(**triple, condition=condition)) == {**triple, "condition": expected}

    claim = TimeClaim(role="observed", value="今天", precision="day", basis="今天")
    content = MemoryContent(**triple, modality="plan", polarity="negated", object_type="课程",
                            context=(("地点", "上海"),), target_time=TargetTime(expression="周末"),
                            time=TimeAnnotation(observed_on=date(2026, 1, 1), claims=(claim,)))
    before = content.model_dump(mode="json")
    assert compact_content(content) == {
        **triple, "modality": "plan", "polarity": "negated", "object_type": "课程",
        "context": [["地点", "上海"]], "target_time": {"expression": "周末"},
        "time": {"observed_on": "2026-01-01", "claims": [
            {"role": "observed", "value": "今天", "precision": "day", "basis": "今天"}]},
    }
    assert content.model_dump(mode="json") == before


@pytest.mark.parametrize("archived", [False, True], ids=["v4", "recorded-v3"])
def test_answer_projection_and_byte_bound_match_the_sent_message(archived):
    from temporal_memory_next.evaluation.recorded_v3 import RecordedV3SemanticAdapter
    from temporal_memory_next.graph.contracts import EvidencePath
    from temporal_memory_next.semantic.contracts import AnswerQualification

    src = source()
    fact = MemoryView(memory_id="m", current_version_id="v", recorded_at=src.known_at, version_ids=("v0", "v"),
                      content=MemoryContent(subject="我", relation="喜欢", object="苹果"),
                      source_ids=(src.source_id,), direct_support=(SourceSupport(source_id=src.source_id),))
    witness = fact.model_copy(update={"current_version_id": "w", "direct_support": None, "version_ids": ("w",)})
    context = AnswerContext(
        status="partial", facts=(fact,), witnesses=(witness,),
        paths=(EvidencePath(node_ids=("我", "苹果"), edge_ids=("e1",), version_ids=("v",), memory_ids=("m",)),),
        qualifications=(AnswerQualification(version_id="v", status="supported", reason="direct"),
                        AnswerQualification(version_id="w", status="not_applicable", reason="modality_mismatch")),
        coverage=Coverage(visible_count=2, returned_count=2),
    )
    original = context.model_dump(mode="json")
    question = "喜欢什么？"
    reply = {"text": "苹果。", "version_citations": ["v"] if archived else ["f1", "w1"]}
    if archived:
        adapter = RecordedV3SemanticAdapter({"answer": reply}, bundle=Path(__file__).resolve().parents[1]
                                            / "docs/contracts/v1.1.0")
        requests = adapter.requests
    else:
        transport = ResponseTransport(reply)
        adapter = RemoteSemanticAdapter(transport)
        requests = transport.requests
    draft = adapter.answer(question, context, sources=(src,))
    messages = requests[0]["payload"]["messages"]
    payload = json.loads(messages[1]["content"])
    assert messages[1]["content"] == json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    expected_bound = 128 + sum(len(message["content"].encode("utf-8")) for message in messages)
    assert answer_input_token_bound(question, context, adapter.protocol, adapter.prompt_version,
                                    sources=(src,)) == expected_bound
    if archived:
        assert payload["context"] == original
        assert draft.version_citations == ("v",)
    else:
        assert draft.version_citations == ("v", "w")
        assert payload["context"].keys() == original.keys()
        fact_row, = payload["context"]["facts"]
        witness_row, = payload["context"]["witnesses"]
        assert "source_ids" not in fact_row
        assert witness_row["source_ids"] == [src.source_id]
        assert payload["context"]["paths"][0]["version_ids"] == ["f1"]
        assert [q["version_id"] for q in payload["context"]["qualifications"]] == ["f1", "w1"]
        for row, vid in [(fact_row, "f1"), (witness_row, "w1")]:
            assert "version_ids" not in row and row["current_version_id"] == vid
            assert row["content"] == {"subject": "我", "relation": "喜欢", "object": "苹果",
                                      "modality": "fact", "polarity": "affirmed"}
    assert context.model_dump(mode="json") == original


def test_answer_citation_handles_resolve_swapped_ids_and_reject_unknown_handles():
    src = source()
    first = MemoryView(memory_id="m1", current_version_id="f2", recorded_at=src.known_at,
                       content=MemoryContent(subject="我", relation="喜欢", object="苹果"),
                       source_ids=(src.source_id,))
    second = MemoryView(memory_id="m2", current_version_id="f1", recorded_at=src.known_at,
                        content=MemoryContent(subject="我", relation="喜欢", object="梨"),
                        source_ids=(src.source_id,))
    context = AnswerContext(status="supported", facts=(first, second),
                            coverage=Coverage(visible_count=2, returned_count=2))
    draft = RemoteSemanticAdapter(ResponseTransport({"text": "苹果和梨。", "version_citations": ["f2", "f1"]})).answer(
        "喜欢什么？", context)
    assert draft.version_citations == ("f1", "f2")

    evidence = EvidencePackage(status="supported", records=(first, second),
                               coverage=Coverage(visible_count=2, returned_count=2))
    bad = RemoteSemanticAdapter(ResponseTransport({"text": "苹果和梨。", "version_citations": ["f1", "f2", "f99"]}))
    result = compose_answer("喜欢什么？", evidence, bad)
    assert result.answer_mode == "fallback" and result.answer_error == "citation_outside_evidence"


@pytest.mark.parametrize(("fact_count", "bad_reply", "expected_error"), [
    (70, "omit_last", "incomplete_evidence_citations"),
    (2, "omit_last", "incomplete_evidence_citations"),
    (20, "empty", "incomplete_evidence_citations"),
    (91, "outside", "citation_outside_evidence"),
])
def test_answer_citations_on_pages_matching_historical_failure_sizes(fact_count, bad_reply, expected_error):
    records = tuple(bind_candidate(f"m{i}", f"version_{i:024x}") for i in range(fact_count))
    evidence = EvidencePackage(status="supported", records=records,
                               coverage=Coverage(visible_count=fact_count, returned_count=fact_count))
    versions = tuple(record.current_version_id for record in records)
    handles = [f"f{i}" for i in range(1, fact_count + 1)]
    transport = ResponseTransport({"text": "这些记录均有依据。", "version_citations": handles})
    adapter = RemoteSemanticAdapter(transport)
    result = compose_answer("有哪些记录？", evidence, adapter)
    wire = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert [row["current_version_id"] for row in wire["context"]["facts"]] == handles
    assert result.answer_mode == "model" and result.version_citations == versions

    incomplete = {"omit_last": handles[:-1], "empty": [], "outside": handles[:-1] + ["f99"]}
    transport.output = {"text": "回答。", "version_citations": incomplete[bad_reply]}
    result = compose_answer("有哪些记录？", evidence, adapter)
    assert result.answer_mode == "fallback" and result.answer_error == expected_error


def test_answer_cannot_cite_pending_proposal_as_evidence():
    record = bind_candidate("m", "version_a")
    evidence = EvidencePackage(status="partial", records=(record,), gaps=("pending_clarification_exists",),
                               coverage=Coverage(visible_count=1, returned_count=1))
    proposal_id = "s1:p0"
    transport = ResponseTransport({"text": "记录待澄清。", "version_citations": ["f1", proposal_id]})
    result = compose_answer("还有其他记录吗？", evidence, RemoteSemanticAdapter(transport),
                            pending_clarifications=({"proposal_id": proposal_id},))
    assert result.answer_draft.version_citations == ("version_a", proposal_id)
    assert result.answer_mode == "fallback" and result.answer_error == "citation_outside_evidence"


def test_shared_answer_version_uses_first_handle_for_cross_references():
    from temporal_memory_next.semantic.answer_size import answer_version_handles

    record = bind_candidate("m", "version_a")
    context = AnswerContext(status="partial", facts=(record,), witnesses=(record,),
                            coverage=Coverage(visible_count=1, returned_count=1))
    assert answer_version_handles(context) == ({"version_a": "f1"}, {"f1": "version_a", "w1": "version_a"})
