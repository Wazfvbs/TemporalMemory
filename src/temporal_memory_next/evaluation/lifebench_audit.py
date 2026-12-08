"""Post-run checks using only a LifeBench plan, query receipts and separate references."""

from collections import Counter
from datetime import datetime


def _by_question(rows):
    by_id = {}
    for row in rows:
        qid = row["question_id"]
        if qid in by_id:
            raise ValueError(f"duplicate_lifebench_question:{qid}")
        by_id[qid] = row
    return by_id


def _direct_sources(record):
    support = record.get("direct_support")
    if support is not None:
        return {entry["source_id"] for entry in support}
    # A legacy version with several historical sources has no unambiguous direct support.
    history = record.get("source_ids", ())
    return set(history) if len(history) == 1 else set()


def _audit_citations(result, source_times, checkpoint):
    evidence = result["evidence"]
    # A historical question may legitimately narrow the checkpoint's knowledge horizon.
    evidence_cutoff = datetime.fromisoformat(evidence["known_as_of"]) if evidence.get("known_as_of") else checkpoint
    cutoff = min(evidence_cutoff, checkpoint)
    facts = evidence.get("records", ())
    records = [*facts, *evidence.get("witnesses", ())]
    versions = {row["current_version_id"]: _direct_sources(row) for row in records}
    required_versions = {row["current_version_id"] for row in facts}
    required_versions.update(q["version_id"] for q in evidence.get("qualifications", ())
                             if q.get("reason") == "project_alias_support" and q["version_id"] in versions)
    version_citations = set(result["version_citations"])
    source_citations = set(result["source_citations"])
    expected_sources = {sid for vid in version_citations for sid in versions.get(vid, ())}

    # Inspect everything returned as evidence, including uncited witnesses. A leaked
    # source can affect an answer even if the final answer omitted its citation.
    observed_sources = set(source_citations)
    inconsistent_quotes = set()
    for record in records:
        observed_sources.update(record.get("source_ids", ()))
        observed_sources.update(versions[record["current_version_id"]])
        for support in record.get("direct_support") or ():
            quote = support.get("quote")
            if quote and quote["source_id"] != support["source_id"]:
                observed_sources.add(quote["source_id"])
                inconsistent_quotes.add(quote["source_id"])
    for field in ("qualifications", "path_qualifications"):
        for qualification in evidence.get(field, ()):
            observed_sources.update(qualification.get("source_ids", ()))

    future_sources = set()
    time_mismatches = set()
    for source in evidence.get("provenance_sources", ()):
        sid = source["source_id"]
        observed_sources.add(sid)
        known_at = datetime.fromisoformat(source["known_at"])
        if known_at > cutoff:
            future_sources.add(sid)
        if sid in source_times and known_at != source_times[sid]:
            time_mismatches.add(sid)
    future_sources.update(sid for sid in observed_sources if sid in source_times and source_times[sid] > cutoff)

    checks = {
        "future_source_ids": sorted(future_sources),
        "unknown_source_ids": sorted(observed_sources - source_times.keys()),
        "source_time_mismatch_ids": sorted(time_mismatches),
        "quote_source_mismatch_ids": sorted(inconsistent_quotes),
        "unresolved_version_ids": sorted(version_citations - versions.keys()),
        "missing_version_citations": sorted(required_versions - version_citations),
        "missing_source_citations": sorted(expected_sources - source_citations),
        "extra_source_citations": sorted(source_citations - expected_sources),
    }
    issues = [name for name, findings in checks.items() if findings]
    if result["status"] != evidence["status"]:
        issues.append("evidence_status_mismatch")
    if result["status"] == "supported" and not (version_citations and source_citations):
        issues.append("supported_without_citations")
    if evidence_cutoff > checkpoint:
        issues.append("evidence_cutoff_mismatch")
    return {**checks, "issues": issues}


def audit_lifebench_run(plan, operations_results, references):
    """Join each planned question to its own checkpoint receipt and human scoring notes.

    All arguments are JSON data. Query receipts use `{op: 'ask', question_id,
    result: <serialized AnswerResult>}` or an `error` in place of `result`.
    The plan supplies the authoritative knowledge cutoff and source times.
    """
    asks = _by_question(op for op in plan["operations"] if op["op"] == "ask")
    predictions = _by_question(row for row in operations_results if row["op"] == "ask")
    refs = _by_question(references)
    if refs.keys() != asks.keys() or predictions.keys() - asks.keys():
        raise ValueError("lifebench_question_ids_outside_assignment")
    source_times = {op["source_id"]: datetime.fromisoformat(op["known_at"])
                    for op in plan["operations"] if op["op"] == "write"}

    questions = []
    for qid, ask in asks.items():
        row = {"question_id": qid, "question": ask["question"], "known_as_of": ask["known_as_of"],
               "reference": refs[qid], "prediction": None, "version_citations": [],
               "source_citations": [], "future_source_ids": []}
        receipt = predictions.get(qid)
        if receipt and receipt.get("prior_write_failures"):
            row["prior_write_failures"] = receipt["prior_write_failures"]
        if receipt is None:
            row.update(status="not_run", issues=["missing_query_result"])
        elif "error" in receipt:
            row.update(status="error", error=receipt["error"], issues=["query_error"])
        else:
            result = receipt["result"]
            row.update(status=result["status"], prediction=result["text"],
                       version_citations=result["version_citations"], source_citations=result["source_citations"])
            row.update({key: result[key] for key in ("answer_mode", "answer_error") if key in result})
            row.update(_audit_citations(result, source_times, datetime.fromisoformat(ask["known_as_of"])))
        questions.append(row)

    return {"question_count": len(questions), "status_counts": dict(Counter(row["status"] for row in questions)),
            "future_source_ids": sorted({sid for row in questions for sid in row["future_source_ids"]}),
            "questions": questions}
