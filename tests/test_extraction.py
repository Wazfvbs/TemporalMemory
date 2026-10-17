import json
from datetime import datetime, timezone

import pytest

from temporal_memory.extraction.llm import LLMExtractor
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError
from temporal_memory.providers import MockChatBackend, ModelCallError


def memory_json(**changes):
    memory = dict(subject="user", predicate="interest", object="茶", modality="preference", condition=None,
                  evidence_text="昨天我开始喜欢茶", start_expression="昨天", end_expression=None, uncertain=False)
    return json.dumps({"memories": [memory | changes]}, ensure_ascii=False)


def extractor(replies, attempts=2):
    return LLMExtractor(StructuredGenerator(MockChatBackend(replies), max_attempts=attempts), {"interest": "兴趣"})


def test_chinese_extraction_uses_source_time_and_retains_evidence(episode_factory):
    episode = episode_factory(source_text="昨天我开始喜欢茶", recorded_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    result = extractor([memory_json()]).extract(episode)
    candidate = result.candidates[0]
    assert candidate.fact.valid_from.isoformat() == "2025-12-31"
    assert candidate.evidence.start_expression == "昨天"
    assert result.attempts[0].model.is_mock is True


@pytest.mark.parametrize("invalid", [
    "```json\n{}\n```", '{"memories":[],"memories":[]}',
    '{"memories":[],"action":"ADD"}', memory_json(object="咖啡"),
    memory_json(predicate="invented"), memory_json(start_expression="明天"),
])
def test_invalid_or_ungrounded_output_retries_then_rejects(episode_factory, invalid):
    with pytest.raises(StructuredOutputError) as error:
        extractor([invalid, invalid]).extract(episode_factory(source_text="昨天我开始喜欢茶"))
    assert len(error.value.attempts) == 2
    assert all(attempt.status != "valid" for attempt in error.value.attempts)
    assert "咖啡" not in str(error.value)


def test_retry_can_recover_without_exposing_old_output(episode_factory):
    backend = MockChatBackend(["bad-json-private-text", memory_json()])
    result = LLMExtractor(StructuredGenerator(backend), {"interest": "兴趣"}).extract(
        episode_factory(source_text="昨天我开始喜欢茶")
    )
    assert len(result.attempts) == 2
    assert "bad-json-private-text" not in json.dumps(backend.calls[-1])


def test_authentication_failure_does_not_retry(episode_factory):
    with pytest.raises(StructuredOutputError) as error:
        extractor([ModelCallError("http_401")]).extract(episode_factory())
    assert len(error.value.attempts) == 1


def test_uncertain_week_onset_is_not_collapsed_to_monday(episode_factory):
    result = extractor([memory_json(evidence_text="上周开始我喜欢茶", start_expression="上周开始")]).extract(
        episode_factory(source_text="上周开始我喜欢茶")
    )
    candidate = result.candidates[0]
    assert candidate.fact.valid_from is None
    assert candidate.evidence.earliest_start != candidate.evidence.latest_start
