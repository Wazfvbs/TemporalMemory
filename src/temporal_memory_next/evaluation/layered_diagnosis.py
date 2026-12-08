"""Post-execution draft review. This reader never constructs or calls a backend."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from .layered_fixtures import read_jsonl
from .layered_replay import save_json


def _sources(records):
    return {source for record in records for source in record["source_ids"]}


def _diagnose(ref, query, writes):
    result = query["result"] or {}
    evidence = result.get("evidence", {})
    request = query["question"]
    cutoff = datetime.fromisoformat(request["known_as_of"])
    eligible = [w for w in writes if w["session_id"] == query["session_id"]
                and datetime.fromisoformat(w["source"]["known_at"]) <= cutoff]
    candidates = [v for call in query["retrieval"] for v in call["candidates"]]
    binding = result.get("query_binding") or {}
    bound = set(binding.get("direct_version_ids", []))
    for path in binding.get("paths", []):
        bound.update(path["version_ids"])
    evidence_rows = [*evidence.get("records", []), *evidence.get("witnesses", [])]
    direct_support = {s["source_id"] for r in evidence_rows for s in (r.get("direct_support") or [])}
    stages = {
        "S.extract": {w["source"]["source_id"] for w in eligible if (w["result"] or {}).get("proposals")},
        "M.commit": {w["source"]["source_id"] for w in eligible if (w["result"] or {}).get("commits")},
        "M.visible_view": _sources(query["view"]["records"]),
        "R.recall": _sources(candidates),
        "S.bind": _sources([v for v in candidates if v["current_version_id"] in bound]),
        "A.evidence": direct_support,
        "A.citations": set(result.get("source_citations", ())),
    }
    alternatives = [set(group) for group in ref["proposed_sufficient_source_sets"]]
    present = {stage: any(required <= seen for required in alternatives) for stage, seen in stages.items()}
    first_loss = next((stage for stage, meets in present.items() if not meets), None)
    expected = {"answered": "supported"}.get(ref["expected_outcome"], ref["expected_outcome"])
    matches = result.get("status") == expected
    if query.get("upstream_write_errors"):
        earliest = "upstream_write_error"
    elif query["execution"] != "COMPLETED":
        earliest = query["execution"]
    elif not present["A.citations"]:
        earliest = first_loss
    elif not matches:
        earliest = "A.answer_status"
    else:
        earliest = None
    return {
        "query_id": ref["query_id"], "execution": query["execution"], "draft_expected_status": ref["expected_outcome"],
        "actual_status": result.get("status"), "status_agrees": matches, "source_group_agrees": present["A.citations"],
        "earliest_observable_difference": earliest,
        "draft_role": ref["evidence_role"], "proposed_source_sets": ref["proposed_sufficient_source_sets"],
        "sources_at_stage": {k: sorted(v) for k, v in stages.items()}, "actual_citations": sorted(stages["A.citations"]),
        "required_claims_for_review": ref["required_claims"], "actual_answer": result.get("text"),
        "content_entailment": "REQUIRES_REVIEW",
    }


def diagnose_layered(output, draft):
    output, draft = Path(output), Path(draft)
    summary = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
    queries = {q["query_id"]: q for q in read_jsonl(output / "queries.jsonl") if q["mode"] == "full"}
    writes = [w for w in read_jsonl(output / "writes.jsonl") if w["mode"] == "full"]
    references = read_jsonl(draft)
    rows = [_diagnose(ref, queries[ref["query_id"]], writes) if ref["query_id"] in queries else
            {"query_id": ref["query_id"], "execution": "NOT_RUN", "earliest_observable_difference": "NOT_RUN"}
            for ref in references]
    observed = [r for r in rows if r["execution"] == "COMPLETED"]
    report = {
        "protocol": summary["protocol"], "mode": "draft_diagnostic_after_execution", "gold_approval": "NOT_APPROVED",
        "draft_sha256": sha256(draft.read_bytes()).hexdigest(), "query_trace_sha256":
            sha256((output / "queries.jsonl").read_bytes()).hexdigest(),
        "reference_questions": len(references), "observed": len(observed),
        "execution_counts": dict(Counter(r["execution"] for r in rows)),
        "observable_difference_counts": dict(Counter(r["earliest_observable_difference"] or "NO_STATUS_OR_GROUP_DIFFERENCE"
                                                     for r in rows)),
        "status_agrees": sum(r["status_agrees"] for r in observed),
        "source_group_agrees": sum(r["source_group_agrees"] for r in observed),
        "status_and_group_agree": sum(r["status_agrees"] and r["source_group_agrees"] for r in observed),
        "rows": rows,
    }
    save_json(output / "diagnosis.json", report)
    return report
