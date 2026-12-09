"""Exercise LifeBench scoring with temporary run bundles and in-process HTTP responses."""

import hashlib
import json
import os

import httpx
import pytest
from pydantic import ValidationError

from temporal_memory_next.evaluation import lifebench_judge as scoring


CUTOFF = "2025-01-01T23:59:59.999999+08:00"
TOMORROW = "2025-01-02T23:59:59.999999+08:00"
POINTS = [{"description": "人物是小李", "score": 6}, {"description": "地点是上海", "score": 4}]
CODES = ("SH", "MH", "TR", "ND", "KU", "CR", "CD", "HI", "UA")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_run(path, cases):
    """cases supplies (qid, categories, status, prediction) in assignment order."""
    path.mkdir()
    ops = [{"op": "write", "source_id": "today", "known_at": CUTOFF}]
    refs, predictions = [], []
    for qid, labels, status, prediction in cases:
        question = f"题目 {qid}？"
        ops.append({"op": "ask", "question_id": qid, "question": question, "known_as_of": CUTOFF,
                    "reference_at": CUTOFF})
        ref = {"question_id": qid, "question": question, "ask_time": CUTOFF[:10],
               "answer": "无法回答" if "Unanswerable" in (labels or []) else "小李去了上海。",
               "score_points": POINTS, "required_events_id": ["secret-event-id"]}
        if labels is not None:
            ref["question_type"] = labels
        refs.append(ref)
        if status == "not_run":
            continue
        row = {"op": "ask", "question_id": qid}
        if status == "error":
            row["error"] = {"code": "write_failure"}
        else:
            records = [] if status == "unknown" else [
                {"current_version_id": "secret-version", "source_ids": ["today"]}]
            row["result"] = {"status": status, "text": prediction, "answer_mode": "semantic",
                             "version_citations": ["secret-version"] if records else [],
                             "source_citations": ["today"] if records else [],
                             "evidence": {"status": status, "records": records, "known_as_of": CUTOFF}}
        predictions.append(row)
    ops.append({"op": "write", "source_id": "tomorrow", "known_at": TOMORROW})
    write_json(path / "plan.json", {"operations": ops})
    write_json(path / "references.json", refs)
    write_rows(path / "predictions.jsonl", predictions)
    # A stale audit must have no bearing on the score, even if valid JSON.
    write_json(path / "audit.json", {"question_count": 0, "questions": []})
    return path


def point(index, verdict):
    return {"point_index": index, "verdict": verdict, "reason": "逐条核对"}


def judgment(*verdicts):
    return scoring.RubricJudgment.model_validate_json(json.dumps(
        {"points": [point(i, verdict) for i, verdict in enumerate(verdicts)]}))


def judged(*verdicts):
    return {"judge_status": "judged", **scoring.score_judgment(POINTS, judgment(*verdicts))}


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


def test_dual_metrics_keep_full_assignment_and_veto_audited_violations(tmp_path):
    cases = [
        ("q1", ["Single_hop", "Multi_hop"], "supported", "小李在上海。"),
        ("q2", ["Unanswerable"], "unknown", "证据不足。"),
        ("q3", ["Single_hop"], "unknown", "无法判断。"),
        ("q4", ["Causal"], "supported", "因为有人邀请。"),
        ("q5", ["Multi_hop"], "not_run", None),
        ("q6", ["Temporal"], "error", None),
        ("q7", ["Temporal"], "unknown", "  "),
    ]
    run = make_run(tmp_path / "run", cases)
    receipts = read_rows(run / "predictions.jsonl")
    receipts[0]["result"]["evidence"]["witnesses"] = [
        {"current_version_id": "future-witness", "source_ids": ["tomorrow"]}]
    receipts[3]["result"]["source_citations"].append("unsourced")
    write_rows(run / "predictions.jsonl", receipts)
    bundle = scoring.load_run_bundle(run)
    results = {"q1": judged("met", "met"), "q2": judged("met", "met"),
               "q3": judged("met", "missed"), "q4": judged("missed", "met")}
    meta = {"mode": "mock", "judge_model": "mock-judge"}
    report = scoring.aggregate_scores(bundle, results, judge_meta=meta)
    assert report["score_protocol"] == "lifebench-score-v1"
    assert (report["assigned"], report["judged"], report["unjudged_count"], report["judge_error_count"]) == (7, 4, 0, 0)
    assert report["judge"]["complete"] is True
    assert report["execution_counts"] == {"completed": 5, "not_run": 1, "error": 1}
    assert report["status_counts"] == {"supported": 2, "unknown": 3, "error": 1, "not_run": 1}
    assert report["answer_mode_counts"]["semantic"] == 5
    assert report["compliance"] == {"future_source_leak_questions": 1, "issue_questions": 4,
                                    "citation_admissible_rate": 0.6}
    assert report["status_by_category"]["SH"] == {"supported": 1, "unknown": 1}
    assert report["status_by_category"]["UA"] == {"unknown": 1}
    assert set(report["status_by_category"]) == set(CODES)
    refusal = report["refusal"]
    assert (refusal["unanswerable_total"], refusal["unanswerable_unknown_count"],
            refusal["unanswerable_honest_refusal_rate"]) == (1, 1, 1.0)
    assert (refusal["answerable_total"], refusal["answerable_unknown_count"]) == (6, 2)
    assert refusal["answerable_wrong_refusal_rate"] == pytest.approx(2 / 6)

    raw, strict = report["rubric"]["raw"], report["rubric"]["protocol_strict"]
    assert (raw["micro_pct"], strict["micro_pct"]) == (42.86, 22.86)
    # Category scores SH/MH/UA/CR/TR = 80/50/100/40/0; SH and MH share q1.
    assert (raw["macro_pct"], raw["covered_categories"], raw["total_categories"]) == (54.0, 5, 9)
    assert strict["macro_pct"] == 26.0
    assert set(raw["by_category"]) == set(CODES)
    assert raw["by_category"]["MH"]["count"] == 2
    assert raw["by_category"]["HI"]["micro_pct"] is None
    assert [raw["thresholds"][key] for key in ("pass_at_60_pct", "pass_at_80_pct", "exact_100_pct")] == [
        42.86, 28.57, 28.57]
    by_id = {item["question_id"]: item for item in report["questions"]}
    assert by_id["q1"]["future_source_ids"] == ["tomorrow"]
    assert by_id["q1"]["strict_ratio"] == by_id["q4"]["strict_ratio"] == 0
    assert by_id["q4"]["issues"] and not by_id["q4"]["future_source_ids"]
    assert all(by_id[q]["judge_status"] == "skipped_no_prediction" and by_id[q]["earned"] == 0
               for q in ("q5", "q6", "q7"))
    # A failed or still unevaluated question remains on its original denominator.
    partial = scoring.aggregate_scores(bundle, {"q1": results["q1"], "q2": {"judge_status": "judge_error"}},
                                       judge_meta=meta)
    assert partial["judge"]["complete"] is False and partial["assigned"] == 7
    assert (partial["judge_error_count"], partial["unjudged_count"]) == (1, 2)
    assert partial["rubric"]["raw"]["micro_pct"] == 14.29


def test_bundle_fingerprints_and_resource_ledgers_are_recomputed(tmp_path):
    run = make_run(tmp_path / "run", [("q1", [], "supported", "小李")])
    ledger = run / "calls" / "run-id"
    ledger.mkdir(parents=True)
    write_rows(ledger / "calls.jsonl", [
        {"status": "error", "retry_count": 0, "latency_seconds": 1, "usage": None},
        {"status": "ok", "retry_count": 1, "latency_seconds": 0.5, "served_model": "served",
         "model_mismatch": True, "usage": {"prompt_tokens": 6, "completion_tokens": 9}},
    ])
    write_rows(ledger / "embedding-calls.jsonl", [
        {"status": "ok", "inputs": 6, "latency_seconds": 0.75}, {"status": "ok", "inputs": 3, "latency_seconds": 1}])
    bundle = scoring.load_run_bundle(run)
    inputs = bundle["inputs"]
    assert [inputs[key] for key in ("plan_sha256", "references_sha256", "predictions_sha256")] == [
        digest(run / filename) for filename in ("plan.json", "references.json", "predictions.jsonl")]
    assert bundle["audit"]["question_count"] == 1
    chat, embedding = bundle["run_resources"]["chat"], bundle["run_resources"]["embedding"]
    assert [chat[key] for key in ("calls", "success_count", "error_count", "retry_count", "latency_seconds")] == [
        2, 1, 1, 1, 1.5]
    assert [chat[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")] == [6, 9, 15]
    assert set(chat["served_models"]) == {"served"}
    assert chat["model_mismatch_count"] == 1
    assert [embedding[key] for key in ("calls", "input_count", "latency_seconds")] == [2, 9, 1.75]
    assert chat["cost"] is embedding["cost"] is bundle["run_resources"]["cost"] is None


def test_question_ids_reused_by_different_people_are_not_paired(tmp_path):
    reports = []
    for person in ("小张", "小王"):
        run = make_run(tmp_path / person, [("qa-0001", ["Temporal"], "supported", f"我是{person}。")])
        write_json(run / "plan.json", {"person": person, **read_json(run / "plan.json")})
        bundle = scoring.load_run_bundle(run)
        reports.append(scoring.aggregate_scores(bundle, {"qa-0001": judged("met", "met")},
                                                judge_meta={"mode": "mock", "judge_model": "mock-judge"}))
    result = scoring.compare_score_reports(*reports)
    assert result["comparison_kind"] == "system_comparison" and result["question_changes"] == []
    assert result["only_in_a"] == result["only_in_b"] == ["qa-0001"]
