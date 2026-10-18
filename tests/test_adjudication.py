from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from temporal_memory.evaluation.adjudication import (
    ADJUDICATION, AI_REPORT, RESULTS, REVIEWS, SCOPES, load_ratification, ratify_report, rescore_saved_runs,
)
from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.scoring import score_queries


ROOT = Path(__file__).resolve().parents[1]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def ratification_root(tmp_path):
    names = ["data/TemporalMemory-Eval-v0.1.0.zip", "experiments/data/source_lock.json", AI_REPORT,
             "experiments/annotations/dev_review_v1.json", "experiments/annotations/dev_native_units_v1.json",
             "experiments/annotations/dev_state_units_v1.json", "experiments/annotations/dev_inputs_v1.json",
             "src/temporal_memory/memory/policy.py", "src/temporal_memory/evaluation/state_scoring.py",
             "src/temporal_memory/evaluation/protocol.py", "src/temporal_memory/evaluation/scoring.py",
             "src/temporal_memory/evaluation/adjudication.py"]
    if not (ROOT / names[0]).is_file():
        pytest.skip("optional original archive is absent")
    for name in names:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    return tmp_path


def ratify(root):
    return ratify_report(root, authorization_text="我认同所有ai审批，请进行下一步", reviewer="project-owner", review_date="2026-10-18")


def test_user_adoption_preserves_all_three_decisions_and_scopes(ratification_root):
    root = ratification_root
    originals = {p: sha256(p.read_bytes()).hexdigest() for p in root.rglob("*.json")}
    result = ratify(root)
    assert result["adopted_unit_count"] == 81 and result["approved_query_count"] == 19
    record = result["adjudication"]
    assert sum(i["user_decision"] == "pass" for i in record["decisions"]) == 33
    assert sum(i["user_decision"] == "revise" for i in record["decisions"]) == 32
    assert sum(i["user_decision"] == "defer" for i in record["decisions"]) == 16
    for flag in ("formal_experiment_approved", "paid_batch_approved", "core_algorithm_change_approved",
                 "native_action_scoring_approved", "full_state_metrics_approved", "independent_human_review"):
        assert record[flag] is False
    assert "TM-S3-001-Q4" not in record["approved_query_ids"]
    assert "TM-S2-001-Q3" in record["approved_query_ids"]
    assert all(sha256(p.read_bytes()).hexdigest() == value for p, value in originals.items())


def test_ratification_requires_authorization_and_does_not_overwrite(ratification_root):
    with pytest.raises(ValueError, match="authorization"):
        ratify_report(ratification_root, authorization_text="", reviewer="user", review_date="2026-10-18")
    assert not (ratification_root / ADJUDICATION).exists()
    ratify(ratification_root)
    before = (ratification_root / ADJUDICATION).read_bytes()
    with pytest.raises(FileExistsError):
        ratify(ratification_root)
    assert (ratification_root / ADJUDICATION).read_bytes() == before


@pytest.mark.parametrize("change", ["promote_deferred", "approve_extra_query", "paid_authority"])
def test_changed_adoption_or_scope_is_rejected(ratification_root, change):
    root = ratification_root
    ratify(root)
    record = json.loads((root / ADJUDICATION).read_bytes())
    reviews = json.loads((root / REVIEWS).read_bytes())
    if change == "promote_deferred":
        next(d for d in record["decisions"] if d["user_decision"] == "defer")["user_decision"] = "pass"
    elif change == "approve_extra_query":
        next(q for q in reviews["queries"] if q["query_id"] == "TM-S3-001-Q4")["track_a_eligible"] = True
    else:
        record["paid_batch_approved"] = True
    write(root / ADJUDICATION, record)
    reviews["adjudication_sha256"] = sha256((root / ADJUDICATION).read_bytes()).hexdigest()
    write(root / REVIEWS, reviews)
    report = json.loads((root / AI_REPORT).read_bytes())
    with pytest.raises(ValueError):
        load_ratification(root, report, sha256((root / AI_REPORT).read_bytes()).hexdigest())


def test_scoped_query_approval_does_not_approve_evidence_or_all_dev(ratification_root):
    root = ratification_root
    ratify(root)
    dataset = ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip")
    reviews = json.loads((root / REVIEWS).read_bytes())
    empty = score_queries(dataset, "dev", (), reviews=reviews)
    assert empty["track_a_approved_count"] == 19 and empty["track_a_metrics"] is None
    assert empty["full_query_count"] == 304 and empty["capability_coverage"]["value"] is None
    assert empty["capability_coverage"]["reviewed_lower_bound"] == 19 / 304
    assert empty["track_a_metric_scopes"] == SCOPES
    reviews["approved_metric_scopes"].append("evidence_precision")
    with pytest.raises(ValueError, match="metric scope"):
        score_queries(dataset, "dev", (), reviews=reviews)


def test_offline_rescore_keeps_missing_and_does_not_rewrite_old_artifacts(ratification_root):
    root = ratification_root
    accepted = ratify(root)
    dataset = ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip")
    scenes = set(i["unit_id"].rsplit("-Q", 1)[0] for i in accepted["adjudication"]["decisions"] if i["kind"] == "query")
    rows = [r for r in dataset.rows("data", "dev") if r["scenario_id"] in scenes]
    path = root / "runs/phase5/structured-fixture"
    write(path / "configuration.json", {"execution_mode": "structured", "runtime": {"generation": {}},
          "pilot": {"split": "dev", "archive_sha256": dataset.sha256}})
    write(path / "run.json", {"completed_scenarios": sorted(scenes), "actual_calls": 0, "calls": []})
    write(path / "summary.json", {"selected_queries": 38, "call_observations": {"actual_calls": 0}})
    predictions = []
    for row in rows:
        write(path / row["scenario_id"] / "trace.json", {"scenario_id": row["scenario_id"], "states": [],
              "writes": [], "retrieval": {}, "source_map": {}})
        for cp in row["checkpoints"]:
            for query in cp["queries"]:
                if query["query_id"] != "TM-S1-001-Q1":
                    gold = query["expected"]
                    predictions.append({"query_id": query["query_id"], "status": "ok", "answer_kind": gold["answer_kind"],
                                        "value": gold["value"], "evidence_event_ids": gold["evidence_event_ids"], "elapsed_ms": 0})
    for variant in ("B0", "B2", "Ours", "Ours_no_path_time"):
        (path / f"{variant}.jsonl").write_text("\n".join(json.dumps(p, ensure_ascii=False) for p in predictions), encoding="utf-8")
    before = {p: sha256(p.read_bytes()).hexdigest() for p in path.rglob("*") if p.is_file()}
    result = rescore_saved_runs(root)
    ours = result["runs"]["structured-fixture"]["variants"]["Ours"]
    assert ours["approved_answer_metrics"]["accuracy"] == {"numerator": 18, "denominator": 19, "value": 18 / 19}
    assert ours["approved_answer_metrics"]["mean_evidence_f1"] is None
    assert ours["full_dev"]["missing"] == 267 and ours["full_dev"]["queries"] == 304
    assert result["formal_experiment"] is False and result["additional_model_calls"] == 0
    assert result["native_action_macro_f1"] is None and (root / RESULTS).is_file()
    assert all(sha256(p.read_bytes()).hexdigest() == value for p, value in before.items())
    with pytest.raises(FileExistsError):
        rescore_saved_runs(root)
