import json
from datetime import date, datetime, timedelta, timezone

import pytest

from temporal_memory.contracts import IngestRequest, SemanticAnalysis, UpdateAction
from temporal_memory.extraction.llm import LLMExtractor, LLMSemanticAnalyzer
from temporal_memory.extraction.pipeline import ModelMemoryPipeline, PipelineError
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.providers import MockChatBackend


def memory(**changes):
    return dict(subject="user", predicate="interest", object="茶", modality="preference", condition=None,
                evidence_text="我喜欢茶", start_expression=None, end_expression=None, uncertain=False) | changes


def extracted(*memories):
    return json.dumps({"memories": list(memories)}, ensure_ascii=False)


def analyzed(**changes):
    return json.dumps(dict(intent="assert", retain=True, uncertain=False, target_fact_id=None,
                           evidence_text=None, relations=[]) | changes, ensure_ascii=False)


def pipeline(manager, replies):
    backend = MockChatBackend(replies)
    generator = StructuredGenerator(backend)
    return ModelMemoryPipeline(
        manager, LLMExtractor(generator, {"interest": "兴趣", "reading": "阅读", "primary_research_direction": "主要研究方向"}),
        LLMSemanticAnalyzer(generator),
    )


def test_prepare_has_no_writes_and_apply_is_replayable(manager, episode_factory):
    service = pipeline(manager, [extracted(memory()), analyzed()])
    episode = episode_factory(source_text="我喜欢茶")
    prepared = service.prepare(episode, processed_at=episode.created_at)
    assert manager.store.list_episodes("u1") == ()
    assert manager.accepted("u1") == ()
    outcomes = service.apply(prepared)
    assert outcomes[0].event.action is UpdateAction.ADD
    assert service.apply(prepared) == outcomes
    persisted = manager.store.get_request(prepared.requests[0].request_id)
    assert persisted.extraction_evidence.evidence_text == "我喜欢茶"
    assert len(persisted.inference_trace) == 2
    assert all(item.status == "valid" for item in persisted.inference_trace)
    assert persisted.analysis.model_version == "fixture-chat@unverified"


def test_uncertain_extraction_cannot_be_promoted_by_analysis(manager, episode_factory):
    service = pipeline(manager, [extracted(memory(uncertain=True)), analyzed()])
    episode = episode_factory(source_text="我喜欢茶")
    result = service.process(episode, processed_at=episode.created_at)
    assert result[0].event.action is UpdateAction.CONFIRM
    assert manager.accepted("u1") == ()


def test_failure_on_second_memory_prevents_all_model_writes(manager, episode_factory):
    source = "我喜欢茶，也在阅读论文"
    service = pipeline(manager, [
        extracted(memory(evidence_text=source), memory(predicate="reading", object="论文", evidence_text=source)),
        analyzed(), "bad-json", "bad-json",
    ])
    episode = episode_factory(source_text=source)
    with pytest.raises(PipelineError) as error:
        service.process(episode, processed_at=episode.created_at)
    assert len(error.value.attempts) == 4
    assert manager.store.list_outcomes("u1") == ()
    assert manager.store.list_episodes("u1") == ()


def test_storage_failure_rolls_back_entire_multi_memory_episode(manager, episode_factory, monkeypatch):
    source = "我喜欢茶，也在阅读论文"
    service = pipeline(manager, [
        extracted(memory(evidence_text=source), memory(predicate="reading", object="论文", evidence_text=source)),
        analyzed(), analyzed(),
    ])
    original = manager.store.add_source
    calls = 0

    def fail_second(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected batch failure")
        original(*args)

    monkeypatch.setattr(manager.store, "add_source", fail_second)
    episode = episode_factory(source_text=source)
    with pytest.raises(RuntimeError, match="batch failure"):
        service.process(episode, processed_at=episode.created_at)
    assert manager.accepted("u1") == ()
    assert manager.store.list_outcomes("u1") == ()
    assert manager.store.list_episodes("u1") == ()


def test_model_calls_run_outside_sqlite_write_transaction(manager, episode_factory):
    service = pipeline(manager, [extracted(memory()), analyzed()])
    backend = service.extractor.generator.backend
    original = backend.generate

    def check(messages, schema):
        assert manager.store._connection.in_transaction is False
        return original(messages, schema)

    backend.generate = check
    episode = episode_factory(source_text="我喜欢茶")
    service.process(episode, processed_at=episode.created_at)


def test_stale_model_analysis_is_rejected_before_any_new_writes(manager, request_factory, episode_factory):
    original = request_factory()
    manager.ingest(original)
    source = "从2026年10月17日起，我明确变更方向为世界模型"
    service = pipeline(manager, [
        extracted(memory(predicate="primary_research_direction", object="世界模型", modality="current_plan",
                         evidence_text=source, start_expression="2026年10月17日")),
        analyzed(intent="replace", target_fact_id="fact_r1", evidence_text="明确变更方向为世界模型",
                 relations=[{"fact_id": "fact_r1", "relation": "different"}]),
    ])
    timestamp = datetime(2026, 10, 16, tzinfo=timezone.utc)
    episode = episode_factory("prepared", source_text=source, recorded_at=timestamp, created_at=timestamp)
    prepared = service.prepare(episode, processed_at=timestamp + timedelta(minutes=1))
    manager.ingest(request_factory(
        "intervening", offset=1, object="另一个方向", valid_from=date(2026, 10, 16),
        source_text="明确变更方向", analysis=SemanticAnalysis(
            intent="replace", target_fact_id="fact_r1", evidence_text="明确变更",
        ),
    ))
    with pytest.raises(ValueError, match="analysis snapshot is stale"):
        service.apply(prepared)
    assert manager.store.get_episode("prepared") is None


def test_phase2_requests_without_new_optional_metadata_still_parse(request_factory):
    request = request_factory()
    payload = request.model_dump(mode="json")
    for key in ("inference_trace", "retrieval_evidence", "extraction_evidence", "analysis_snapshot"):
        payload.pop(key)
    payload["analysis"].pop("uncertain")
    assert IngestRequest.model_validate_json(json.dumps(payload)) == request


def test_legacy_request_fingerprint_replays_by_validated_content(manager, request_factory, monkeypatch):
    request = request_factory()
    outcome = manager.ingest(request)
    monkeypatch.setattr(manager.store, "get_fingerprint", lambda _: "legacy-schema-hash")
    assert manager.ingest(request) == outcome


@pytest.mark.parametrize("changes", [
    {"relations": []},
    {"relations": [{"fact_id": "hallucinated", "relation": "different"}]},
    {"target_fact_id": "hallucinated"},
    {"evidence_text": "来源中不存在的证据"},
])
def test_relation_output_must_cover_known_memories_and_ground_its_evidence(manager, request_factory, episode_factory, changes):
    manager.ingest(request_factory(predicate="interest", object="茶", modality="preference"))
    bad = analyzed(relations=[{"fact_id": "fact_r1", "relation": "different"}])
    payload = json.loads(bad) | changes
    reply = json.dumps(payload, ensure_ascii=False)
    service = pipeline(manager, [
        extracted(memory(object="咖啡", evidence_text="我喜欢咖啡")), reply, reply,
    ])
    timestamp = datetime(2026, 10, 16, tzinfo=timezone.utc)
    episode = episode_factory("new", source_text="我喜欢咖啡", recorded_at=timestamp, created_at=timestamp)
    with pytest.raises(PipelineError):
        service.process(episode, processed_at=timestamp)
    assert manager.store.get_episode("new") is None
    assert len(manager.accepted("u1")) == 1
