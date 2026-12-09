"""Exercise LifeBench scoring with temporary run bundles and in-process HTTP responses."""

import hashlib
import json
import os

import httpx
import pytest
from pydantic import ValidationError

from scripts import score_next_lifebench as cli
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
def isolate_judge(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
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


def test_offline_cli_backfills_historical_types_in_memory_without_network(tmp_path, monkeypatch, capsys):
    run = make_run(tmp_path / "legacy", [("qa-0001", None, "supported", "小李"),
                                         ("q42", None, "unknown", "无法回答。")])
    original = {p.name: digest(p) for p in run.iterdir()}
    person = tmp_path / "person"
    (person / "QA_all").mkdir(parents=True)
    write_json(person / "QA_all" / "QA.json", [
        {"question_type": ["Temporal", "Causal"]}, {"question_id": "q42", "question_type": ["Unanswerable"]}])
    monkeypatch.setattr(cli, "build_judge_transport", lambda *a, **kw: pytest.fail("offline transport constructed"))
    output = tmp_path / "offline"
    args = ["--run-dir", str(run), "--output", str(output), "--person-dir", str(person)]
    assert cli.main(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "offline_only" and summary["raw_micro_pct"] is None
    report = read_json(output / "scores.json")
    assert report["rubric"] is None and report["assigned"] == 2
    assert report["status_by_category"]["TR"] == report["status_by_category"]["CR"] == {"supported": 1}
    assert report["refusal"]["unanswerable_total"] == 1
    assert report["refusal"]["unanswerable_honest_refusal_rate"] == 1.0
    assert report["judge"]["judge_model"] is None
    meta = read_json(output / "meta.json")
    assert meta["judge_prompt_version"] == "lifebench-judge-binary-v1"
    assert meta["references_sha256"] == original["references.json"]
    assert {p.name: digest(p) for p in run.iterdir()} == original
    with pytest.raises(SystemExit):
        cli.main(args)
    with pytest.raises(ValueError):
        scoring.compare_score_reports(report, report)


def mock_gateway(monkeypatch, responses):
    """Use real transport budgeting/auditing while dispatching every POST in memory."""
    calls = []
    original_client = httpx.Client

    def handler(request):
        body = json.loads(request.content)
        data = json.loads(body["messages"][-1]["content"])
        assert set(data) == {"question", "ask_time", "reference_answer", "score_points", "prediction"}
        assert all(set(p) == {"point_index", "description", "score"} for p in data["score_points"])
        assert "secret-version" not in request.content.decode() and "secret-event-id" not in request.content.decode()
        calls.append((body["model"], data["question"], str(request.url)))
        verdicts = responses[(body["model"], data["question"])]
        completion = {"points": [point(i, verdict) for i, verdict in enumerate(verdicts)]}
        return httpx.Response(200, json={"model": "gateway-" + body["model"],
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(completion)}}]})

    def make_client(**options):
        return original_client(transport=httpx.MockTransport(handler), **options)

    monkeypatch.setattr(httpx, "Client", make_client)
    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_MODEL", "default-model")
    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_BASE_URL", "https://default.invalid/v1")
    monkeypatch.setenv("TEMPORAL_MEMORY_JUDGE_API_KEY", "")
    return calls


def live_args(run, output, model, budget):
    return ["--run-dir", str(run), "--output", str(output), "--live", "--judge-model", model,
            "--judge-base-url", "https://judge.invalid/v1", "--audit-payloads", "none",
            "--max-requests", str(budget)]


def test_live_budget_resume_isolated_judges_and_both_comparison_modes(tmp_path, monkeypatch, capsys):
    cases = [("q1", ["Single_hop"], "supported", "小李在上海。"),
             ("q2", ["Temporal"], "supported", "小李回来。")]
    run = make_run(tmp_path / "run", cases)
    original = {p.name: digest(p) for p in run.iterdir()}
    calls = mock_gateway(monkeypatch, {
        ("a", "题目 q1？"): ("met", "missed"), ("a", "题目 q2？"): ("met", "met"),
        ("b", "题目 q1？"): ("missed", "met"), ("b", "题目 q2？"): ("met", "met"),
        ("c", "题目 q1？"): ("met", "met"), ("c", "题目 q2？"): ("met", "missed"),
    })
    a, b, c = [tmp_path / name for name in ("judge-a", "judge-b", "judge-c")]
    assert cli.main(live_args(run, a, "a", 1)) != 0
    first = read_rows(a / "judge_rows.jsonl")
    assert [(r["question_id"], r["judge_status"]) for r in first] == [("q1", "judged")]
    report = read_json(a / "scores.json")
    assert report["assigned"] == 2 and report["unjudged_count"] == 1
    assert report["judge"]["complete"] is False and report["judge_error_count"] == 0
    assert report["rubric"]["raw"]["micro_pct"] == 30
    assert len(calls) == 1
    before = {str(p.relative_to(a)): digest(p) for p in a.rglob("*") if p.is_file()}
    with pytest.raises(SystemExit):
        cli.main(live_args(run, a, "other", 2) + ["--resume"])
    assert {str(p.relative_to(a)): digest(p) for p in a.rglob("*") if p.is_file()} == before
    assert cli.main(live_args(run, a, "a", 2) + ["--resume"]) == 0
    report = read_json(a / "scores.json")
    assert report["assigned"] == report["judged"] == 2 and report["judge"]["complete"] is True
    assert report["judge_resources"]["calls"] == report["judge"]["model_mismatch_count"] == 2
    assert set(report["judge"]["served_models"]) == {"gateway-a"}
    assert [row["question_id"] for row in read_rows(a / "judge_rows.jsonl")] == ["q1", "q2"]
    assert [question for _, question, _ in calls] == ["题目 q1？", "题目 q2？"]

    assert cli.main(live_args(run, b, "b", 2)) == 0
    assert not list(b.rglob("payloads.jsonl"))
    assert {p.name: digest(p) for p in run.iterdir()} == original
    capsys.readouterr()
    assert cli.main(["--compare", str(a / "scores.json"), str(b / "scores.json")]) == 0
    diff = json.loads(capsys.readouterr().out)
    assert diff["comparison_kind"] == "inter_judge_agreement"
    assert (diff["shared_judged_questions"], diff["question_exact_agreement_rate"]) == (2, 0.5)
    assert diff["question_mean_abs_diff"] == pytest.approx(1.0)
    assert diff["point_total"] == 4 and diff["point_exact_agreement_rate"] == 0.5
    assert diff["point_cohens_kappa"] == pytest.approx(-1 / 3)
    disagreement, = diff["disagreed_questions"]
    assert disagreement["question_id"] == "q1" and len(disagreement["point_differences"]) == 2

    changed = make_run(tmp_path / "other-system", [(*cases[0][:3], "另一系统回答"), cases[1]])
    with pytest.raises(SystemExit):
        cli.main(live_args(changed, a, "a", 2) + ["--resume"])
    assert len(calls) == 4
    assert cli.main(live_args(changed, c, "c", 2)) == 0
    output = tmp_path / "comparison.json"
    assert cli.main(["--compare", str(a / "scores.json"), str(c / "scores.json"), "--output", str(output)]) == 0
    diff = read_json(output)
    assert diff["comparison_kind"] == "system_comparison"
    assert [diff[key] for key in ("improved_questions", "regressed_questions", "unchanged_questions")] == [1, 1, 0]
    assert {q["question_id"] for q in diff["question_changes"]} == {"q1", "q2"}
    for key in ("raw", "protocol_strict"):
        assert diff[key]["micro_pct"] == {"a": 80.0, "b": 80.0, "delta_pct": 0.0}
        categories = diff[key]["by_category"]
        assert set(categories) == set(CODES)
        assert categories["SH"]["delta_pct"] == 40 and categories["TR"]["delta_pct"] == -40
        assert categories["UA"]["delta_pct"] is None
    assert all(url == "https://judge.invalid/v1/chat/completions" for _, _, url in calls)


def test_failed_judgment_is_retried_and_skipped_receipts_cost_no_requests(tmp_path, monkeypatch):
    run = make_run(tmp_path / "run", [
        ("q1", ["Single_hop"], "supported", "小李在上海。"), ("q2", ["Multi_hop"], "unknown", "无法确定。"),
        ("q3", [], "unknown", "  "), ("q4", [], "error", None), ("q5", [], "not_run", None)])
    responses = {("judge", "题目 q1？"): ("met",), ("judge", "题目 q2？"): ("met", "missed")}
    calls = mock_gateway(monkeypatch, responses)
    output = tmp_path / "scores"
    args = live_args(run, output, "judge", 10)
    assert cli.main(args) != 0
    assert [row["judge_status"] for row in read_rows(output / "judge_rows.jsonl")] == [
        "judge_error", "judged", "skipped_no_prediction", "skipped_no_prediction", "skipped_no_prediction"]
    assert len(calls) == 2
    assert read_json(output / "scores.json")["judge_error_count"] == 1
    responses[("judge", "题目 q1？")] = ("met", "met")
    assert cli.main(args + ["--resume"]) == 0
    assert [q for _, q, _ in calls] == ["题目 q1？", "题目 q2？", "题目 q1？"]
    last = read_rows(output / "judge_rows.jsonl")[-1]
    assert (last["question_id"], last["judge_status"]) == ("q1", "judged")
    report = read_json(output / "scores.json")
    assert report["judge_error_count"] == report["unjudged_count"] == 0
    assert report["judge"]["complete"] is True and report["judged"] == 2
    assert len(report["questions"]) == report["assigned"] == 5
    assert report["rubric"]["raw"]["micro_pct"] == 32.0


@pytest.mark.parametrize("interruption", ["partial_utf8", "missing_newline", "bad_interior_row"])
def test_resume_preserves_committed_journal_rows_after_interruption(tmp_path, monkeypatch, interruption):
    cases = [("q1", [], "supported", "小李。"), ("q2", [], "supported", "上海。")]
    run = make_run(tmp_path / "run", cases)
    calls = mock_gateway(monkeypatch, {
        ("judge", "题目 q1？"): ("met", "missed"), ("judge", "题目 q2？"): ("missed", "met")})
    output = tmp_path / "resume"
    args = live_args(run, output, "judge", 1)
    assert cli.main(args) != 0
    journal = output / "judge_rows.jsonl"
    first = journal.read_bytes()
    if interruption == "bad_interior_row":
        broken = b"bad row\n" + first
        journal.write_bytes(broken)
        with pytest.raises(SystemExit):
            cli.main(args + ["--resume"])
        assert journal.read_bytes() == broken and len(calls) == 1
        return

    if interruption == "partial_utf8":
        journal.write_bytes(first + '{"reason": "判'.encode("utf-8")[:-1])
    else:
        journal.write_bytes(first.rstrip(b"\r\n"))
    assert cli.main(args + ["--resume"]) == 0
    assert [q for _, q, _ in calls] == ["题目 q1？", "题目 q2？"]
    assert [r["question_id"] for r in read_rows(journal)] == ["q1", "q2"]
    assert read_json(output / "scores.json")["judge"]["complete"] is True


def test_mock_smoke_official_categories_and_degenerate_agreement(tmp_path):
    categories = ["Single_hop", "Multi_hop", "Temporal", "Pattern_recognition(Non-declarative)",
                  "Knowledge_update", "Causal", "Conflict", "Hidden_info", "Unanswerable"]
    assert list(scoring.CATEGORY_CODES.items()) == list(zip(categories, CODES, strict=True))
    run = make_run(tmp_path / "run", [("q", categories, "unknown", "无法回答")])
    output = run / "scores" / "mock"
    assert cli.main(["--mock", "--run-dir", str(run), "--output", str(output)]) == 0
    report = read_json(output / "scores.json")
    assert report["judge"]["judge_model"] == "mock-judge" and report["judge"]["complete"] is True
    assert list(report["rubric"]["raw"]["by_category"]) == list(CODES)
    assert report["rubric"]["raw"]["micro_pct"] == report["rubric"]["raw"]["macro_pct"] == 100
    assert report["rubric"]["raw"]["covered_categories"] == 9 and report["assigned"] == 1
    diff = scoring.compare_score_reports(report, report)
    assert diff["point_cohens_kappa"] is None and diff["disagreed_questions"] == []
    assert diff["point_total"] == 2 and diff["point_exact_agreement_rate"] == 1
    with pytest.raises(ValueError):
        scoring.compare_score_reports({**report, "score_protocol": "different"}, report)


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


@pytest.mark.parametrize("options", [
    ["--mock", "--max-requests", "2"], ["--offline-only", "--judge-model", "model"],
    ["--mock", "--offline-only"], ["--audit-payloads", "none"], ["--live"], ["--live", "--max-requests", "0"],
    ["--resume"], ["--compare", "a.json", "b.json", "--mock"],
])
def test_cli_rejects_incompatible_modes_without_output(tmp_path, options):
    output = tmp_path / "unused"
    with pytest.raises(SystemExit) as caught:
        cli.main(["--run-dir", str(tmp_path / "run"), "--output", str(output), *options])
    assert caught.value.code != 0 and not output.exists()
