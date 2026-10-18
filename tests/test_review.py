"""Review reads frozen dev artifacts; it never executes or approves experiments."""

import copy
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
from threading import Thread

import pytest

from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.review.data import ReviewRepository, diff_states, event_findings
from temporal_memory.review.server import make_server


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data/TemporalMemory-Eval-v0.1.0.zip"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def review(tmp_path):
    if not ARCHIVE.is_file():
        pytest.skip("optional diagnostic archive is absent")
    archive = tmp_path / "data" / ARCHIVE.name
    archive.parent.mkdir()
    shutil.copy2(ARCHIVE, archive)
    for name in ("data/source_lock.json", "annotations/dev_review_v1.json",
                 "annotations/dev_inputs_v1.json", "annotations/dev_native_units_v1.json",
                 "annotations/dev_state_units_v1.json"):
        source = ROOT / "experiments" / name
        destination = tmp_path / "experiments" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    dataset = ArchiveDataset(archive)
    row = next(r for r in dataset.rows("data", "dev") if r["scenario_id"] == "TM-S6-001")
    run = tmp_path / "runs/phase5/fixture"
    config = {"execution_mode": "structured", "started_at": "2026-10-18T00:00:00Z",
              "pilot": {"split": "dev", "archive_sha256": dataset.sha256},
              "runtime": {"generation": {"max_tokens": 2048}}}
    write_json(run / "configuration.json", config)
    write_json(run / "run.json", {"completed_scenarios": [row["scenario_id"]], "actual_calls": 0, "calls": []})
    write_json(run / "summary.json", {"selected_queries": 5, "call_observations": {"actual_calls": 0}})
    empty = {"episodes": [{"episode_id": "opaque-one"}], "facts": [], "histories": {}, "sources": {}}
    states = [{"checkpoint_id": cp["checkpoint_id"], "after_event_id": cp["after_event_id"],
               "B0": copy.deepcopy(empty), "versioned": copy.deepcopy(empty)} for cp in row["checkpoints"]]
    write_json(run / row["scenario_id"] / "trace.json", {
        "scenario_id": row["scenario_id"], "source_map": {"opaque-one": row["events"][0]["event_id"]},
        "states": states, "writes": [], "retrieval": {}})
    write_json(run / "Ours-score.json", {"archive_sha256": dataset.sha256, "split": "dev", "details": []})
    (run / "Ours.jsonl").write_text(json.dumps({"query_id": "TM-S6-001-Q4", "status": "not_supported"}) + "\n", encoding="utf-8")
    return ReviewRepository(tmp_path)


def test_review_only_reads_dev_oracle(review, monkeypatch):
    calls = []
    original = ArchiveDataset.rows

    def observe(self, view, split):
        assert split == "dev"
        calls.append((view, split))
        return original(self, view, split)

    monkeypatch.setattr(ArchiveDataset, "rows", observe)
    repository = ReviewRepository(review.root)
    assert calls == [("data", "dev")]
    manifest = repository.manifest()
    assert manifest["dev_scenarios"] == 56 and manifest["dev_queries"] == 304
    assert manifest["capabilities"]["read_only"] is True
    assert manifest["capabilities"]["model_calls"] is False


def test_late_evidence_query_keeps_earlier_known_cutoff(review):
    scene = review.scenario("fixture", "TM-S6-001")
    query = next(q for q in scene["queries"] if q["query_id"] == "TM-S6-001-Q4")
    assert query["checkpoint_id"].endswith("CP3")
    assert query["visible_event_ids"] == ["TM-S6-001-E1", "TM-S6-001-E2"]
    assert query["known_as_of"] < query["checkpoint_time"]
    assert query["predictions"]["Ours"]["status"] == "not_supported"
    assert query["predictions"]["B0"] == {"status": "missing", "correct": None}
    assert "未独立人工审核" in query["reference_status"]
    assert "expected" in query  # display only; no query construction from gold


def test_full_dev_keeps_unrun_queries_and_unapproved_labels(review):
    assert review.queries("fixture")["count"] == 5
    full = review.queries("fixture", full=True)
    assert full["count"] == 304
    absent = review.scenario("fixture", "TM-S1-002")
    assert absent["has_trace"] is False and absent["checkpoints"] == []
    assert all(q["predictions"]["Ours"]["correct"] is None for q in absent["queries"])
    reviewed = review.scenario("fixture", "TM-S1-001")
    assert reviewed["events"][0]["engineering_native_units"]
    assert all(not q["support"].get("track_a_approved", False) for q in reviewed["queries"] if q["support"])


def test_snapshots_keep_reference_and_missing_source_separate(review):
    scene = review.scenario("fixture", "TM-S6-001")
    cp = scene["checkpoints"][2]
    assert cp["B0"] == cp["versioned"]
    assert cp["missing_episode_ids"]["versioned"] == ["TM-S6-001-E2", "TM-S6-001-E3"]
    assert cp["reference_state"] is not None
    assert "protected_units" in cp and "protected_results" in cp


def test_findings_distinguish_policy_from_execution_and_unreviewed_manual():
    fact = {"fact_id": "new", "subject": "user", "predicate": "city", "object": "上海",
            "modality": "current_plan", "valid_from": None, "valid_to": None}
    manual = {"memories": [{"memory": dict(fact, modality="current_fact")}]}
    write = {"request": {"candidate": fact, "analysis": {"relations": [{"relation": "complementary"}]}},
             "outcome": {"event": {"action": "CONFIRM", "reason": "requires review"}}}
    issues = event_findings({"event_id": "e"}, [write], manual)
    assert {i["stage"] for i in issues} == {"policy", "relations", "extraction"}
    assert all(i["level"] == "lead" for i in issues)
    failure = event_findings({"event_id": "e"}, [{"status": "parse_error", "error_code": "incomplete_completion",
        "attempts": [{"task": "extraction"}]}], {})
    assert failure[0]["level"] == "recorded" and failure[0]["stage"] == "extraction"
    assert "不是语义 CONFIRM" in failure[0]["detail"]


def test_diff_keeps_revision_fields_and_source_changes_distinct():
    old = {"facts": [{"fact_id": "one", "valid_to": None}], "sources": {"one": ["s1"]}}
    new = {"facts": [{"fact_id": "one", "valid_to": "2026-10-01"}, {"fact_id": "two"}],
           "sources": {"one": ["s1", "s2"], "two": ["s2"]}}
    diff = diff_states(old, new)
    assert diff["changed"][0]["fields"] == ["valid_to"]
    assert diff["added"] == [{"fact_id": "two"}] and diff["removed"] == []
    assert diff["source_changes"][0]["added_source_ids"] == ["s2"]


@pytest.mark.parametrize("target", ["../fixture", "fixture/../../", "", "validation", "test"])
def test_run_scope_is_allowlisted(review, target):
    with pytest.raises(ValueError):
        review.overview(target)


def test_mismatched_source_and_split_are_rejected(review):
    run = review.run_path("fixture")
    config = json.loads((run / "configuration.json").read_bytes())
    config["pilot"]["split"] = "test"
    write_json(run / "configuration.json", config)
    with pytest.raises(ValueError, match="source/split"):
        review.scenario("fixture", "TM-S6-001")
    lock = review.root / "experiments/data/source_lock.json"
    write_json(lock, {"archive_sha256": "0" * 64})
    with pytest.raises(ValueError, match="audited archive"):
        ReviewRepository(review.root)


@pytest.fixture
def review_http(review):
    server = make_server(review.root, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def request(server, path, method="GET", headers=None):
    connection = HTTPConnection(*server.server_address, timeout=10)
    connection.request(method, path, headers=headers or {})
    response = connection.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    connection.close()
    return result


def test_review_http_serves_only_static_allowlist_and_get_api(review_http):
    for path in ("/", "/review.css", "/review.js", "/api/manifest", "/api/queries?run=fixture"):
        status, headers, body = request(review_http, path)
        assert status == 200 and body
        assert headers["Cache-Control"] == "no-store"
        assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert request(review_http, "/api/scenario?run=fixture&id=TM-S6-001")[0] == 200
    assert request(review_http, "/api/approve", "POST")[0] == 405
    for path in ("/.env", "/../.env", "/data/test.jsonl", "/api/files", "/assets/../../.env"):
        assert request(review_http, path)[0] == 404
    for path in ("/api/scenario?run=fixture&id=TM-S1-009", "/api/overview?run=../fixture",
                 "/api/overview?run=fixture&run=fixture"):
        assert request(review_http, path)[0] == 400
    assert request(review_http, "/api/manifest", headers={"Host": "other.example"})[0] == 403
    assert request(review_http, "/api/manifest", headers={"Origin": "https://other.example"})[0] == 403


def test_reading_all_review_views_never_modifies_artifacts(review, review_http):
    def snapshot():
        return {str(p.relative_to(review.root)): sha256(p.read_bytes()).hexdigest()
                for p in review.root.rglob("*") if p.is_file()}
    before = snapshot()
    review.overview("fixture")
    review.queries("fixture", full=True)
    review.calls("fixture")
    request(review_http, "/api/overview?run=fixture")
    request(review_http, "/api/scenario?run=fixture&id=TM-S6-001")
    request(review_http, "/api/notes", "POST")
    assert snapshot() == before


@pytest.fixture
def approval(review):
    names = ["experiments/reports/phase5_ai_review_v1.json", "src/temporal_memory/memory/policy.py",
             "src/temporal_memory/evaluation/state_scoring.py", "src/temporal_memory/evaluation/protocol.py"]
    for name in names:
        target = review.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    return review


def test_ai_report_is_complete_scoped_advice_with_no_approval(approval):
    value = approval.approval()
    report = value["report"]
    assert value["source_matches"] is True
    assert len(report["items"]) == len({i["id"] for i in report["items"]}) == 81
    assert report["counts"]["query"] == {"pass": 19, "revise": 3, "defer": 16}
    assert report["reviewer"]["independent"] is False and report["reviewer"]["blind"] is False
    assert report["changes_track_a"] is False and report["native_macro_f1_authorized"] is False
    assert all(i["formal_approval"] is False for i in report["items"])
    assert "TM-S3-001-Q4" not in report["recommended_track_a_queries"]
    # Poor real execution is not a reason to remove an otherwise suitable item.
    q = next(i for i in report["items"] if i["unit_id"] == "TM-S2-001-Q3")
    assert q["recommend_track_a"] is True and q["observed"]["Ours"]["correct"] is False


def test_ai_report_remains_available_without_local_run_artifacts(approval):
    approval.run_root = approval.root / "absent-runs"
    assert approval.manifest()["runs"] == []
    assert approval.manifest()["ai_review_available"] is True
    assert len(approval.approval()["report"]["items"]) == 81


def test_ai_report_flags_stale_code_without_altering_frozen_judgments(approval):
    path = approval.root / "src/temporal_memory/memory/policy.py"
    path.write_text("# simulated later policy revision\n", encoding="utf-8")
    value = approval.approval()
    assert value["source_matches"] is False
    assert value["report"]["counts"]["query"]["pass"] == 19


@pytest.mark.parametrize("mutation", ["future_evidence", "forged_quote", "duplicate_unit", "formal_approval"])
def test_ai_report_rejects_unsafe_or_misattributed_content(approval, mutation):
    path = approval.root / "experiments/reports/phase5_ai_review_v1.json"
    raw = json.loads(path.read_bytes())
    item = next(i for i in raw["items"] if i["unit_id"] == "TM-S6-001-Q4")
    if mutation == "future_evidence":
        source = next(e for e in approval.rows["TM-S6-001"]["events"] if e["event_id"].endswith("E3"))
        item["source_events"].append({k: source[k] for k in ("event_id", "recorded_at", "text")})
    elif mutation == "forged_quote":
        item["source_events"][0]["text"] += " fabricated"
    elif mutation == "duplicate_unit":
        raw["items"].append(raw["items"][0])
    else:
        raw["formal_approval"] = True
    write_json(path, raw)
    with pytest.raises(ValueError):
        approval.approval()


def test_ai_report_api_is_read_only_and_keeps_formal_labels_unchanged(approval):
    paths = list((approval.root / "experiments/annotations").glob("*.json"))
    before = {str(p): sha256(p.read_bytes()).hexdigest() for p in paths}
    server = make_server(approval.root, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = request(server, "/api/approval")
        assert status == 200 and json.loads(body)["recommendations_only"] is True
        assert request(server, "/approval.js")[0] == 200
        assert request(server, "/api/approval", "POST")[0] == 405
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert before == {str(p): sha256(p.read_bytes()).hexdigest() for p in paths}
    assert all(not u["track_a_eligible"] for u in json.loads(paths[0].read_bytes()).get("queries", []))
