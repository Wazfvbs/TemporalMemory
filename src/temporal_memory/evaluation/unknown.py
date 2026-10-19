"""Common UNKNOWN explanations from budgeted, known-time observations.

Diagnostic assertions never become accepted facts or graph edges. This module
does not compose answers, consult reference answers, or call a model.
"""

from __future__ import annotations

from itertools import combinations
import json


VERSION = "unknown-evidence-v1"


def _size(records):
    return len(json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _related(fact, spec):
    if spec.operation == "graph":
        return ((fact.subject, fact.predicate) == ("user", "participates_in") and fact.object == spec.intermediate
                or (fact.subject, fact.predicate) == (spec.intermediate, spec.predicate))
    return (fact.subject, fact.predicate) == (spec.subject, spec.predicate)


def _known_requests(store, user, query):
    visible = {e.event_id: e for e in query.available_evidence}
    for outcome in store.list_outcomes(user):
        # Filter metadata before reading the corresponding request/source.
        if outcome.event.created_at > query.known_as_of:
            continue
        request = store.get_request(outcome.event.update_id)
        if request is None or request.episode.episode_id not in visible:
            continue
        event = visible[request.episode.episode_id]
        if (request.processed_at > query.known_as_of or request.episode.recorded_at > query.known_as_of
                or request.episode.source_text != event.text):
            continue
        yield request, outcome


def _known_pending(store, user, query, spec):
    requests = list(_known_requests(store, user, query))
    resolved = {r.resolves_request_id for r, o in requests if r.resolves_request_id and o.event.action.value != "CONFIRM"}
    for request, outcome in requests:
        if (outcome.event.action.value != "CONFIRM" or request.request_id in resolved
                or not _related(request.candidate, spec)):
            continue
        evidence = request.extraction_evidence
        if evidence is None or evidence.evidence_text not in request.episode.source_text or request.candidate.object not in evidence.evidence_text:
            continue
        yield request, {
            "fact": request.candidate.model_dump(mode="json"),
            "event_ids": [request.episode.episode_id], "request_id": request.request_id,
            "role": "pending_assertion", "stored_action": "CONFIRM",
            "uncertain": request.analysis.uncertain,
        }


def explain_unknown(store, user, query, spec, selected, all_records, *, fact_budget, context_chars):
    """Account for the union of original selected facts and supplemental context.

    The original answer and original retrieval are untouched. Rejected date
    ranges can explain missing history; pending claims remain explicitly pending.
    """
    visible = {e.event_id for e in query.available_evidence}
    charged = [r.context() for r in selected]
    if len(charged) > fact_budget or _size(charged) > context_chars:
        raise ValueError("original retrieval exceeds explanation evidence budget")
    ids = {r.fact.fact_id for r in selected}
    context, supplemental, pending_uncertainty = [], [], {}
    for record in selected:
        if _related(record.fact, spec):
            context.append((record.fact, record.event_ids, "accepted_fact"))
    pool = [(r.fact, r.event_ids, r.context() | {"event_ids": list(r.event_ids), "role": "accepted_fact"})
            for r in all_records if spec.operation != "graph" and _related(r.fact, spec)]
    # Keep graph retrieval/path semantics unchanged; its selected facts may
    # explain lack of a path, but no extra graph route is manufactured here.
    if spec.operation != "graph":
        for request, record in _known_pending(store, user, query, spec):
            pool.append((request.candidate, tuple(record["event_ids"]), record))
            pending_uncertainty[request.candidate.fact_id] = request.analysis.uncertain
    exhausted = False
    for fact, events, record in sorted(pool, key=lambda item: (item[0].recorded_at, item[0].fact_id)):
        if fact.fact_id in ids:
            continue
        if fact.recorded_at > query.known_as_of or not set(events) <= visible or fact.source_episode_id not in events:
            raise ValueError("diagnostic assertion exceeds known_as_of/visible provenance")
        proposed = charged + [record]
        if len(proposed) > fact_budget or _size(proposed) > context_chars:
            exhausted = True
            continue
        charged = proposed
        ids.add(fact.fact_id)
        supplemental.append(record)
        context.append((fact, tuple(events), record["role"]))
    if any(f.recorded_at > query.known_as_of or not set(events) <= visible for f, events, _ in context):
        raise ValueError("selected diagnostic context contains future evidence")
    gaps = set()
    if not context:
        gaps.add("no_relevant_visible_evidence")
    if exhausted:
        gaps.add("evidence_budget_exhausted")
    if any(f.valid_from is None or f.valid_to is None for f, _, _ in context):
        gaps.add("unknown_time_boundary")
    if query.valid_at and not any(f.contains(query.valid_at) is True and role == "accepted_fact" for f, _, role in context):
        gaps.add("no_accepted_interval_proves_requested_date")
    if any(role == "pending_assertion" for _, _, role in context):
        gaps.add("unresolved_assertion_not_accepted")
    if any(pending_uncertainty.get(f.fact_id) for f, _, _ in context):
        gaps.add("uncertain_assertion_not_fact")
    if any(f.condition is not None for f, _, _ in context):
        gaps.add("condition_not_established")
    if any("plan" in f.modality for f, _, _ in context):
        gaps.add("plan_does_not_establish_fact")
    if spec.operation == "graph":
        gaps.add("no_verified_answer_path")
    # A confirmed conflict needs explicit equal conditions and a proven overlap.
    # Legacy null is unknown, so it cannot establish conditional equality.
    policies = [set(outcome.policy_config.single_valued_predicates) for _, outcome in _known_requests(store, user, query)]
    single_valued = set.intersection(*policies) if policies else set()
    conflict = spec.predicate in single_valued and any(
        left.condition is not None and left.condition == right.condition
        and (left.subject, left.predicate, left.modality) == (right.subject, right.predicate, right.modality)
        and left.object != right.object and left.overlaps(right) is True
        and (left.contains(query.valid_at) is True and right.contains(query.valid_at) is True if query.valid_at
             else left.retired_at is None and right.retired_at is None)
        for (left, _, _), (right, _, _) in combinations(context, 2)
    )
    values = {f.object for f, _, _ in context}
    if conflict:
        category = "conflicting_evidence"
        message = "同一已标注条件与重叠时间内存在不同断言；条件是否满足及冲突尚需核对，无法给出确定答案。"
    elif query.valid_at and "no_accepted_interval_proves_requested_date" in gaps:
        category = "insufficient_evidence"
        message = "当前已知观察未建立覆盖所问日期的已接纳有效区间；变化日期或边界仍不明确，无法确定。"
    elif len(values) > 1 or "unresolved_assertion_not_accepted" in gaps:
        category = "unresolved_evidence"
        message = "存在不同值或待确认断言，尚未形成可确定的记忆视图；这些断言未被自动当作事实。"
    else:
        category = "insufficient_evidence"
        message = "当前可见且预算内的证据不足以形成确定答案。"
    if not context:
        message += "没有可引用的相关证据，不生成引用。"
    known = [{"fact_id": f.fact_id, "event_ids": list(events), "role": role,
              "subject": f.subject, "predicate": f.predicate, "object": f.object,
              "modality": f.modality, "condition_observed": "unknown" if f.condition is None else "known",
              "recorded_at": f.recorded_at.isoformat(),
              "assertion_uncertain": pending_uncertainty.get(f.fact_id),
              "valid_from": f.valid_from.isoformat() if f.valid_from else None,
              "valid_to": f.valid_to.isoformat() if f.valid_to else None}
             for f, events, role in context]
    return {"version": VERSION, "category": category, "message": message,
            "gaps": sorted(gaps), "known_evidence": known,
            "event_ids": sorted({e for _, events, _ in context for e in events}),
            "supplemental_records": supplemental,
            "budget": {"combined_fact_count": len(charged), "fact_budget": fact_budget,
                       "context_chars": _size(charged), "context_char_budget": context_chars}}


def audit_unknown_explanation(trace, query, spec, store, user, *, all_records, selected, fact_budget, context_chars):
    """Recompute from storage, never trust caller-supplied pending/source claims."""
    expected = explain_unknown(store, user, query, spec, selected, all_records,
                               fact_budget=fact_budget, context_chars=context_chars)
    if trace != expected:
        raise ValueError("unknown explanation differs from known-time persisted evidence")
    return expected
