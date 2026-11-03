"""Bounded direct recall alongside the unchanged state/graph engines.

Factual eligibility comes from the shared graph projection. Non-factual
records are recalled as statements (plans/preferences/negations), never as
proof that the corresponding event happened or condition holds.
"""
from temporal_memory.graph.state import StateGraphService
from temporal_memory.query.catalog import object_type


def _statement_key(record):
    f = record.memory
    return (f.subject, f.predicate, f.object, f.modality, f.condition, record.condition_scope,
            f.valid_from, f.valid_to,
            record.assertion_id if record.condition_scope == "unknown" else None)


def _representative(group, by_id, policy, spec):
    """Reduce interchangeable direct confirmations, never a joint proof.

    Qualification has already seen the complete source set. State decisions,
    historical support, observations, transitions and conflicts stay intact.
    """
    ids = group["assertion_ids"]
    if (len(ids) < 2 or spec.mode != "latest_known" or group["status"] != "supported"
            or group["predicate"] in policy.single_valued_predicates
            or group["support_kind"] not in {"direct", "reported_statement_only"}):
        return ids
    records = [by_id[aid][0] for aid in ids]
    if any(r.polarity != "affirmed" or r.content_status != "explicit"
           or r.condition_scope == "unknown" or r.current_observation or r.transition is not None
           or set(r.uncertainty_dimensions) & {"content", "condition", "modality"} for r in records):
        return ids
    signatures = {(_statement_key(r), r.evidence.earliest_start, r.evidence.latest_start,
                   r.evidence.earliest_end, r.evidence.latest_end, tuple(r.uncertainty_dimensions)) for r in records}
    if len(signatures) != 1:
        return ids
    # Prefer a short sufficient source; recency only breaks ties between
    # equivalent confirmations and never establishes factual validity.
    return [min(ids, key=lambda aid: (len(by_id[aid][1].source_text),
                                     -by_id[aid][0].known_at.timestamp(), aid))]


def recall(store, policy, sid, spec, graph_query, *, ranked_ids=(), relevant_ids=None):
    snapshot = StateGraphService(store, policy).project(graph_query)
    # Use projection inputs as the canonical snapshot for factual evidence.
    by_id = {i.record.assertion_id: (i.record, i.source) for i in snapshot.inputs}
    scoped = [r for r, source in by_id.values() if r.memory.subject == spec.subject]
    groups, seen = [], set()
    types = {v.strip().casefold() for v in spec.object_types}

    def matches(r):
        f = r.memory
        return ((not spec.target or f.object == spec.target)
                and (spec.condition_filter is None or f.condition == spec.condition_filter)
                and (not types or object_type(r) in types)
                and (not spec.modalities or f.modality in spec.modalities))

    for edge in snapshot.edges:
        if edge.subject != spec.subject:
            continue
        if not any(matches(by_id[aid][0]) and by_id[aid][0].memory.object == edge.object
                   for aid in edge.assertion_ids):
            continue
        blocked = edge.condition_status != "supported" or any(
            r in {"negative_evidence_requires_review", "state_negated_without_replacement"}
            for r in edge.reasons)
        eligible = (not blocked and edge.state_status in {"supported", "not_applicable"}
                    and (spec.mode != "strict_history" or edge.temporal_status == "supported"))
        groups.append({"assertion_ids": list(edge.assertion_ids), "status":
            "conflicting" if edge.temporal_status == "conflicting" or edge.state_status == "conflicting"
            else "supported" if eligible else "unknown",
            "subject": edge.subject, "predicate": edge.predicate, "object": edge.object,
            "temporal_status": edge.temporal_status, "condition_status": edge.condition_status,
            "reasons": list(edge.reasons), "support_kind": edge.kind})
        seen.update(edge.assertion_ids)

    statement_groups = {}
    for r in scoped:
        if r.assertion_id in seen or not matches(r):
            continue
        # Factual positives must pass the shared resolver, not a parallel
        # newest-record rule. Their absence cannot resurrect an older state.
        if r.memory.modality in {"current_fact", "historical_fact"} and r.polarity != "negated":
            continue
        clear = (r.content_status == "explicit" and r.polarity != "unknown" and r.condition_scope != "unknown"
                 and not set(r.uncertainty_dimensions) & {"content", "modality", "condition"})
        # A reported conditional plan is recallable WITH its condition; this
        # does not mean that the condition is satisfied or the plan completed.
        key = _statement_key(r)
        previous = statement_groups.get(key)
        if previous is not None:
            previous["assertion_ids"].append(r.assertion_id)
            if previous["polarity"] != r.polarity:
                previous["status"] = "conflicting"
                previous["reasons"].append("opposing_reported_statements")
            continue
        group = {"assertion_ids": [r.assertion_id], "status":
            "supported" if clear and spec.mode == "latest_known" else "unknown",
            "subject": r.memory.subject, "predicate": r.memory.predicate, "object": r.memory.object,
            "modality": r.memory.modality, "polarity": r.polarity,
            "condition": r.memory.condition, "condition_scope": r.condition_scope,
            "support_kind": "reported_statement_only", "temporal_status": "unknown",
            "reasons": ["statement_recall_not_event_completion_or_condition_satisfaction"]}
        statement_groups[key] = group
        groups.append(group)

    # Relevance chooses answer topics, never a subset of a topic's proof.
    if relevant_ids is not None:
        selected_ids = set(relevant_ids)
        def topic(aid):
            r = by_id[aid][0]
            return (r.memory.subject, r.memory.predicate, r.memory.object, r.memory.modality,
                    r.memory.condition, r.condition_scope)
        selected_topics = {topic(aid) for aid in selected_ids if aid in by_id}
        groups = [g for g in groups if any(topic(aid) in selected_topics for aid in g["assertion_ids"])]
    # Reorder whole proof groups, never remove contradictory/dependent evidence
    # or restrict the state resolver to just the ranked candidates.
    order = {key: i for i, key in enumerate(ranked_ids)}
    groups.sort(key=lambda g: min((order.get(aid, len(order)) for aid in g["assertion_ids"]), default=len(order)))
    selections = []
    for group in groups:
        original = list(group["assertion_ids"])
        chosen = _representative(group, by_id, policy, spec)
        selections.append({"source_assertion_ids": original, "selected_assertion_ids": list(chosen),
            "rule": "equivalent_direct_confirmation" if chosen != original else "complete_evidence_group"})
        group["assertion_ids"] = chosen
    selected, ids, sources = [], set(), {}
    incomplete = False
    for group in groups:
        proposed = ids | set(group["assertion_ids"])
        proposed_sources = {by_id[aid][1].episode_id: by_id[aid][1] for aid in proposed}
        if (len(selected) + 1 > spec.fact_budget or len(proposed) > spec.assertion_budget
                or sum(len(s.source_text) for s in proposed_sources.values()) > spec.context_char_budget):
            incomplete = True
            continue
        selected.append(group)
        ids, sources = proposed, proposed_sources
    supported = any(g["status"] == "supported" for g in selected)
    conflict = any(g["status"] == "conflicting" for g in selected)
    status = ("conflicting" if conflict else "partial" if supported and (incomplete or any(
        g["status"] != "supported" for g in selected)) else "supported" if supported else
        "insufficient_evidence")
    evidence = [{"assertion": by_id[aid][0].model_dump(mode="json"),
                 "source": by_id[aid][1].model_dump(mode="json")} for aid in sorted(ids)]
    return {"kind": "recall", "status": status, "evidence": evidence,
            "evidence_selection": {"protocol": "recall-evidence-v2", "groups": selections},
            "qualifications": selected, "incomplete": incomplete,
            "budget": {"fact_count": len(selected), "assertion_count": len(ids),
                       "available_fact_count": len(groups), "omitted_fact_count": len(groups) - len(selected),
                       "source_chars": sum(len(s.source_text) for s in sources.values())},
            "gaps": (["answer_evidence_budget_exceeded"] if incomplete else []) +
                    (["strict_history_statement_support_unavailable"] if spec.mode == "strict_history"
                     and any(g["support_kind"] == "reported_statement_only" for g in selected) else [])}
