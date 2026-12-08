"""Four comparison controls share public inputs, evidence budgets and cutoffs."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from temporal_memory_next.application.contracts import EvidenceBudget
from temporal_memory_next.bootstrap import build_backend

from temporal_memory_next.evaluation import graphiti
from temporal_memory_next.evaluation.layered_fixtures import read_jsonl
from temporal_memory_next.evaluation.runner import compare_predictions, run_comparison, score_comparison


AT = datetime(2026, 4, 1, tzinfo=timezone.utc)


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in rows),encoding="utf-8")


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("comparison")
    inputs, fixtures = tmp/"data", tmp/"fixtures"
    inputs.mkdir()
    fixtures.mkdir()
    dates = lambda month: {"valid_from":f"2026-{month}-01", "valid_to":f"2026-{month}-28"}
    specs = [
        {"subject":"林","relation":"参与","object":"夏岛","time":dates("01")},
        {"subject":"夏岛","relation":"使用","object":"铜镜","time":dates("02")},
        {"subject":"我","relation":"居住","object":"甲"},
        {"subject":"我","relation":"居住","object":"乙"},
    ]
    sources, proposals = [], []
    for i, content in enumerate(specs):
        sid = str(i)
        text = "".join(content[k] for k in ("subject","relation","object"))+"。"
        at = (AT+timedelta(days=i)).isoformat()
        sources.append(dict(source_id=sid, session_id="arbitrary", sequence=i+1, text=text, known_at=at, message_at=at))
        prop = {"content":content}
        if i==3:
            prop.update(intent="correct", compare_to={"object":"甲"})
        proposals.append({"text":text,"proposals":[prop]})
    needs = [
        ("较早的关联",0,{"subject":"林","object":"铜镜","wants_association":True}),
        ("普通关联",1,{"subject":"林","object":"铜镜","wants_association":True}),
        ("严格共时",1,{"subject":"林","object":"铜镜","wants_association":True,
                      "mode":"strict_history","valid_on":"2026-01-10"}),
        ("要求未知类型",1,{"subject":"林","object":"铜镜","wants_association":True,"object_type":"vehicle"}),
        ("直接查一月的设备",1,{"subject":"夏岛","relation":"使用","mode":"strict_history","valid_on":"2026-01-10"}),
        ("现有住所",3,{"subject":"我","relation":"居住"}),
    ]
    queries, intents = [], []
    for i, (question, index, need) in enumerate(needs):
        path = need.get("wants_association",False)
        queries.append({"session_id":"arbitrary","query_id":f"q{i}","question":question,"reference_at":sources[index]["known_at"],
                        "known_as_of":sources[index]["known_at"],"checkpoint_after_source":str(index),
                        "structured_request":{"kind":"association" if path else "recall", "mode":need.get("mode","latest_known"),
                                              "valid_on":need.get("valid_on")}})
        selection = {"steps":[{"relation":"参与"},{"relation":"使用"}]} if path else {"direct":[{"relation":need["relation"]}]}
        intents.append({"question":question,"need":need,**selection})
    write_rows(inputs/"sources.jsonl",sources)
    write_rows(inputs/"queries.jsonl",queries)
    write_rows(fixtures/"proposals.jsonl",proposals)
    write_rows(fixtures/"intents.jsonl",intents)
    output = tmp/"run"
    manifest = run_comparison(inputs,fixtures,output)
    return inputs,output,manifest,read_jsonl(output/"predictions.jsonl")


def test_comparison_shared_writes_real_cosine_and_cutoff_checks(trial):
    inputs,run,manifest,rows = trial
    assert manifest["prefix_full"] == {"PASS":24}
    assert manifest["shared_versioned_read_views"] == {"cases":12,"different":0}
    assert all(manifest["embedding_measurements"]["full"][s]["offline_texts"] > 0
               for s in ("B0","B2","Ours","Ablation"))
    full = {(r["system"],r["case_id"]):r for r in rows if r["mode"]=="full"}
    assert set(full["B0","q5"]["source_citations"]) == {"2","3"}
    assert full["Ours","q5"]["source_citations"] == ["3"]
    assert full["B0","q5"]["recall"][0]["coverage"]["reason"] == "cosine_over_all_visible_assertions"
    assert full["Ours","q0"]["status"] == "unknown"
    assert len(full["Ours","q1"]["result"]["evidence"]["paths"][0]["edge_ids"]) == 2
    assert full["B2","q1"]["status"] == full["B0","q1"]["status"] == "unknown"
    assert full["Ours","q2"]["status"] == "unknown" and full["Ablation","q2"]["status"] == "supported"
    for qid in ("q3","q4"):
        assert full["Ours",qid]["status"] == full["Ablation",qid]["status"] == "unknown"
    writes = read_jsonl(run/"writes.jsonl")
    assert len(writes) == 16 and {r["writer"] for r in writes} == {"append","versioned"}
    assert [r["changes"] for r in writes if r["writer"]=="append"] == [["add"]]*8
    assert all(r["result"]["evidence"]["budget"]==manifest["configuration"]["evidence_budget"] for r in rows)
    assert not (inputs/"expected.draft.jsonl").exists()


def test_same_future_in_both_trajectories_is_still_rejected(trial):
    inputs,_,_,rows = trial
    tampered = deepcopy([r for r in rows if r["system"]=="Ablation" and r["case_id"]=="q0"])
    for r in tampered:
        r["source_citations"].append("1")
        r["result"]["query_binding"]["direct_version_ids"].append("out-of-snapshot")
    result = compare_predictions(tampered,read_jsonl(inputs/"sources.jsonl"))[0]
    assert result["outcome"] == "FAIL" and result["different_fields"] == []
    assert result["outside_visible"] == ["1"] and result["outside_visible_versions"] == ["out-of-snapshot"]


def test_raw_paging_tokens_remain_replayable_and_page_boundary_changes_fail(trial, tmp_path):
    inputs, _, _, _ = trial
    sources = read_jsonl(inputs/"sources.jsonl")
    subset = tmp_path/"inputs"
    subset.mkdir()
    write_rows(subset/"sources.jsonl", sources)
    write_rows(subset/"queries.jsonl", [read_jsonl(inputs/"queries.jsonl")[-1]])
    out = tmp_path/"paged"
    manifest = run_comparison(subset, inputs.parent/"fixtures", out, budget=EvidenceBudget(max_versions=1))
    assert manifest["prefix_full"] == {"PASS":4}
    pair = [r for r in read_jsonl(out/"predictions.jsonl") if r["system"] == "B0"]
    pages = [r["result"]["evidence"]["page"] for r in pair]
    assert pages[0]["snapshot_id"] != pages[1]["snapshot_id"]
    for row, page in zip(pair, pages, strict=True):
        read = build_backend(out/row["mode"]/"append"/"memory.sqlite3")["query"]
        second = read.evidence_page(row["session_id"], page["next_cursor"])
        assert second.page.number == 2 and second.page.snapshot_id == page["snapshot_id"]
        first_ids = set(row["version_citations"])
        assert len(second.records) == 1 and second.records[0].current_version_id not in first_ids
        assert page["total_pages"] == page["eligible_facts"] == 2
    for field, changed in (("number", 2), ("next_cursor", None), ("omitted_versions", ["unexpected"])):
        different = deepcopy(pair)
        different[0]["result"]["evidence"]["page"][field] = changed
        assert compare_predictions(different, sources)[0]["different_fields"] == ["result"]


def test_separate_scoring_and_immutable_prediction_verification(trial,tmp_path):
    inputs,run,_,_ = trial
    draft = tmp_path/"draft.jsonl"
    write_rows(draft, [dict(query_id=f"q{i}",expected_outcome="unknown",proposed_sufficient_source_sets=[])
                       for i in range(6)])
    import shutil
    copy = tmp_path/"sealed"
    copy.mkdir()
    for name in ("manifest.json","predictions.jsonl","writes.jsonl"):
        shutil.copyfile(run/name,copy/name)
    report = score_comparison(copy,inputs,draft)
    assert report["scores"]["B0"]["assigned"] == 6
    assert (copy/"scores.json").is_file() and (copy/"comparison.md").is_file()
    with pytest.raises(FileExistsError):
        score_comparison(copy,inputs,draft)
    tampered = tmp_path/"tampered"
    tampered.mkdir()
    for name in ("manifest.json","predictions.jsonl","writes.jsonl"):
        shutil.copyfile(run/name,tampered/name)
    with (tampered/"predictions.jsonl").open("a",encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(ValueError,match="prediction_digest_mismatch"):
        score_comparison(tampered,inputs,draft)


def test_graphiti_absence_or_version_mismatch_never_yields_predictions(monkeypatch):
    def missing(_name):
        raise graphiti.PackageNotFoundError
    monkeypatch.setattr(graphiti,"version",missing)
    adapter = graphiti.GraphitiAdapter("9.8.7")
    assert adapter.common_tasks([],[],configuration={})["availability"] == "not_available"
    monkeypatch.setattr(graphiti,"version",lambda _name:"9.8.6")
    mismatch = adapter.common_tasks([],[],configuration={})
    assert mismatch["availability"] == "version_not_pinned_or_mismatch" and mismatch["score"] is None
    monkeypatch.setattr(graphiti,"version",lambda _name:"9.8.7")
    assert adapter.common_tasks([],[],configuration={})["execution"] == "NOT_RUN"
