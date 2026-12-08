"""Offline checks for LifeBench's post-run comparison and citation audit."""

from temporal_memory_next.evaluation.lifebench_audit import audit_lifebench_run


FIRST_CUTOFF = "2025-01-01T23:59:59.999999+08:00"
SECOND_CUTOFF = "2025-01-02T23:59:59.999999+08:00"


def plan_and_references():
    operations, refs = [], []
    for day, cutoff in enumerate((FIRST_CUTOFF, SECOND_CUTOFF), 1):
        qid, sid = f"q{day}", f"s{day}"
        operations.append({"op": "write", "source_id": sid, "known_at": cutoff})
        operations.append({"op": "ask", "question_id": qid, "question": "谁来了？", "known_as_of": cutoff})
        refs.append({"question_id": qid, "question": "谁来了？", "ask_time": cutoff[:10],
                     "answer": f"答案{day}", "score_points": [f"要点{day}"], "required_events_id": [day]})
    return {"operations": operations}, refs


def receipt(qid, version, sid, cutoff):
    return {"op": "ask", "question_id": qid,
            "result": {"status": "supported", "text": "小陈到了。", "version_citations": [version],
                       "source_citations": [sid], "evidence": {
                           "status": "supported", "known_as_of": cutoff,
                           "records": [{"current_version_id": version, "source_ids": [sid],
                                        "direct_support": [{"source_id": sid}]}],
                           "witnesses": [], "provenance_sources": [{"source_id": sid, "known_at": cutoff}]}}}


def test_uses_checkpoint_evidence_and_joins_references_by_question_id():
    plan, refs = plan_and_references()
    first = receipt("q1", "old-version", "s1", FIRST_CUTOFF)
    second = receipt("q2", "new-version", "s2", SECOND_CUTOFF)
    # Revisions share lineage. Only the current version's direct source supports its new value.
    second["result"]["evidence"]["records"][0].update(version_ids=["old-version", "new-version"],
                                                       source_ids=["s1", "s2"])
    audit = audit_lifebench_run(plan, [second, first], reversed(refs))
    assert audit["status_counts"] == {"supported": 2}
    assert audit["future_source_ids"] == []
    for row, ref in zip(audit["questions"], refs, strict=True):
        assert row["issues"] == []
        assert row["reference"] == ref
        assert row["prediction"] == "小陈到了。"
    assert audit["questions"][1]["source_citations"] == ["s2"]


def test_future_source_leak_from_citation_or_uncited_evidence_uses_planned_cutoff():
    plan, refs = plan_and_references()
    first = receipt("q1", "v1", "s1", FIRST_CUTOFF)
    result = first["result"]
    result["version_citations"].append("invented")
    result["source_citations"].append("s2")
    # A forged earlier source date or wider evidence cutoff must not conceal a leak.
    evidence = result["evidence"]
    evidence["known_as_of"] = SECOND_CUTOFF
    evidence["provenance_sources"].extend([
        {"source_id": "s2", "known_at": FIRST_CUTOFF},
        {"source_id": "unplanned", "known_at": SECOND_CUTOFF},
    ])
    late = receipt("q2", "v2", "s2", SECOND_CUTOFF)
    audit = audit_lifebench_run(plan, [first, late], refs)
    early_row, late_row = audit["questions"]
    assert early_row["future_source_ids"] == ["s2", "unplanned"]
    assert early_row["unknown_source_ids"] == ["unplanned"]
    assert early_row["extra_source_citations"] == ["s2"]
    assert early_row["source_time_mismatch_ids"] == ["s2"]
    assert early_row["unresolved_version_ids"] == ["invented"]
    assert "evidence_cutoff_mismatch" in early_row["issues"]
    assert late_row["issues"] == []


def test_future_witness_without_provenance_or_citation_is_detected():
    plan, refs = plan_and_references()
    first = receipt("q1", "v1", "s1", FIRST_CUTOFF)
    first["result"]["evidence"]["witnesses"].append({"current_version_id": "w2", "source_ids": ["s2"]})
    early = audit_lifebench_run(plan, [first], refs)["questions"][0]
    assert early["future_source_ids"] == ["s2"]
    assert early["source_citations"] == ["s1"]


def test_historical_query_can_narrow_the_checkpoint():
    plan, refs = plan_and_references()
    second = receipt("q2", "historical", "s1", FIRST_CUTOFF)
    row = audit_lifebench_run(plan, [second], refs)["questions"][1]
    assert row["issues"] == []
    second["result"]["source_citations"].append("s2")
    row = audit_lifebench_run(plan, [second], refs)["questions"][1]
    assert row["future_source_ids"] == ["s2"]


def test_identity_witness_citation_and_inconsistent_quote_checked_for_fallback():
    plan, refs = plan_and_references()
    first = receipt("q1", "fact", "s1", FIRST_CUTOFF)
    result = first["result"]
    result.update(answer_mode="fallback", answer_error="incomplete_evidence_citations")
    evidence = result["evidence"]
    evidence["witnesses"].append({"current_version_id": "identity", "source_ids": ["s1"]})
    evidence["qualifications"] = [{"version_id": "identity", "reason": "project_alias_support"}]
    evidence["records"][0]["direct_support"][0]["quote"] = {"source_id": "s2", "text": "未来的原文"}
    early = audit_lifebench_run(plan, [first], refs)["questions"][0]
    assert early["answer_mode"] == "fallback" and early["answer_error"] == result["answer_error"]
    assert early["missing_version_citations"] == ["identity"]
    assert early["quote_source_mismatch_ids"] == early["future_source_ids"] == ["s2"]


def test_unknown_answer_with_no_citations_distinct_from_missing_and_failed_queries():
    plan, refs = plan_and_references()
    unknown = {"op": "ask", "question_id": "q1", "prior_write_failures": 1, "result": {
        "status": "unknown", "text": "没有证据。", "version_citations": [], "source_citations": [],
        "evidence": {"status": "unknown", "records": [], "known_as_of": FIRST_CUTOFF}}}
    audit = audit_lifebench_run(plan, [unknown], refs)
    assert audit["status_counts"] == {"unknown": 1, "not_run": 1}
    assert audit["questions"][0]["issues"] == []
    assert audit["questions"][0]["prior_write_failures"] == 1
    assert audit["questions"][1]["issues"] == ["missing_query_result"]
    failed = {"op": "ask", "question_id": "q2", "error": {"code": "budget_exhausted"}}
    last = audit_lifebench_run(plan, [unknown, failed], refs)["questions"][1]
    assert last["status"] == "error" and last["error"] == failed["error"]
    assert last["reference"] == refs[1] and last["prediction"] is None
