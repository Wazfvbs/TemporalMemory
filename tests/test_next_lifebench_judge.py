"""Exercise LifeBench scoring with temporary run bundles and in-process HTTP responses."""

import json
import os

import httpx
import pytest
from pydantic import ValidationError

from temporal_memory_next.evaluation import lifebench_judge as scoring


CUTOFF = "2025-01-01T23:59:59.999999+08:00"
POINTS = [{"description": "人物是小李", "score": 6}, {"description": "地点是上海", "score": 4}]


def point(index, verdict):
    return {"point_index": index, "verdict": verdict, "reason": "逐条核对"}


def judgment(*verdicts):
    return scoring.RubricJudgment.model_validate_json(json.dumps(
        {"points": [point(i, verdict) for i, verdict in enumerate(verdicts)]}))


@pytest.fixture(autouse=True)
def isolate_judge(monkeypatch):
    for key in os.environ.copy():
        if key.startswith("TEMPORAL_MEMORY_JUDGE_"):
            monkeypatch.delenv(key)

    def forbid_real_request(*args, **kwargs):
        pytest.fail("LifeBench scoring tests attempted a real HTTP request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbid_real_request)


def test_local_weighted_scoring_orders_by_index_and_keeps_binary_verdicts():
    points = [{"description": "甲", "score": 2.5}, {"description": "乙", "score": 5},
              {"description": "丙", "score": 0.5}]
    response = scoring.RubricJudgment.model_validate_json(json.dumps({
        "points": [point(2, "met"), point(0, "met"), point(1, "missed")]}))
    result = scoring.score_judgment(points, response)
    assert (result["earned"], result["max_score"], result["ratio"]) == (3.0, 8.0, 0.375)
    assert [item["point_index"] for item in result["points"]] == [0, 1, 2]
    assert [item["verdict"] for item in result["points"]] == ["met", "missed", "met"]


@pytest.mark.parametrize("indices", [[0], [0, 0], [0, 2]])
def test_missing_duplicate_or_out_of_range_point_indices_fail(indices):
    response = scoring.RubricJudgment.model_validate_json(json.dumps({
        "points": [point(index, "met") for index in indices]}))
    with pytest.raises(ValueError, match="judge_point_index_mismatch"):
        scoring.score_judgment(POINTS, response)


@pytest.mark.parametrize("points", [[], [{"score": 2}], [{"description": "甲"}],
                                    [{"description": "甲", "score": 0}], [{"description": "甲", "score": -2}]])
def test_invalid_reference_rubric_is_rejected(points):
    with pytest.raises(ValueError):
        scoring.score_judgment(points, judgment("met"))


@pytest.mark.parametrize("raw", [
    {"points": [point(0, "met")], "earned": 1000},
    {"points": [{**point(0, "missed"), "awarded": 5}]},
    {"points": [point("0", "met")]}, {"points": [point(-1, "met")]},
    {"points": [point(0, "partial")]}, {"points": [{**point(0, "met"), "reason": ""}]},
])
def test_strict_binary_judge_schema_rejects_extra_or_coerced_fields(raw):
    with pytest.raises(ValidationError):
        scoring.RubricJudgment.model_validate_json(json.dumps(raw))


def test_judge_only_receives_public_prediction_and_rubric():
    captured = []

    class Transport:
        def complete(self, *, task, payload):
            captured.append((task, payload))
            return {"points": [point(0, "missed"), point(1, "met")]}

    enriched = [{**p, "required_events_id": ["hidden"]} for p in POINTS]
    with pytest.raises(ValueError, match="judge_inputs_require_text"):
        scoring.judge_question(Transport(), question="是谁？", ask_time=CUTOFF,
                               reference_answer="小李在上海。", score_points=enriched,
                               prediction={"text": "上海。", "evidence": {"private": True}})
    score = scoring.judge_question(Transport(), question="是谁？", ask_time=CUTOFF,
                                   reference_answer="小李在上海。", score_points=enriched, prediction="上海。")
    assert score["ratio"] == 0.4
    (task, payload), = captured
    assert task == "judge" and set(payload) == {"messages"}
    system, user = payload["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    assert json.loads(user["content"]) == {
        "question": "是谁？", "ask_time": CUTOFF, "reference_answer": "小李在上海。",
        "score_points": [dict(point_index=i, **p) for i, p in enumerate(POINTS)], "prediction": "上海。"}


def test_builder_requires_its_own_environment_and_validates_before_creating_output(tmp_path, monkeypatch):
    env = tmp_path / "judge.env"
    env.write_text("TEMPORAL_MEMORY_QWEN_MODEL=writable\nTEMPORAL_MEMORY_QWEN_BASE_URL=http://127.0.0.1/v1\n",
                   encoding="utf-8")
    output = tmp_path / "judge"
    with pytest.raises(ValueError):
        scoring.build_judge_transport(output, 1, env_file=env)
    assert not output.exists()

    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_BASE_URL", "https://unused.invalid/v1")
    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_MODEL", "configured")
    configured = scoring.build_judge_transport(output, 4, env_file=env, model_override="override",
                                               base_url_override="https://override.invalid/v1",
                                               audit_payloads_override="none")
    assert configured.model == "override"
    assert configured.url == "https://override.invalid/v1/chat/completions"
    assert configured.audit_dir.parent == output / "calls"
    assert (configured.temperature, configured.max_tokens, configured.timeout) == (0, 2048, 60)
    assert (configured.max_requests, configured.max_retries, configured.audit_payloads) == (4, 1, "none")


@pytest.mark.parametrize(("key", "value"), [
    ("MAX_TOKENS", "0"), ("MAX_ATTEMPTS", "no"), ("AUDIT_PAYLOADS", "all"),
    ("TIMEOUT_SECONDS", "nan"), ("TIMEOUT_SECONDS", "0"), ("ENABLE_THINKING", "maybe"),
])
def test_invalid_judge_options_do_not_create_audit_directory(tmp_path, monkeypatch, key, value):
    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_" + key, value)
    output = tmp_path / "judge"
    with pytest.raises(ValueError):
        scoring.build_judge_transport(output, 5, env_file=tmp_path / "missing",
                                      model_override="judge", base_url_override="https://unused.invalid/v1")
    assert not output.exists()
