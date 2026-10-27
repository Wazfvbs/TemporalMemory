"""Read adapters: HTTP compatibility wrappers and memory presentation."""
from temporal_memory.api.contracts import QuerySpec, now
from temporal_memory.api.instrumentation import wire
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.query.runtime import (
    evidence, execute_query, graph_request, graph_view, query_draft, time_fields,
)

def memory_view(store, policy, sid, cutoff, *, spec=None):
    spec = spec or QuerySpec(kind="graph", known_as_of=cutoff)
    records = store.assertions(sid, known_at=cutoff)
    annotations = {a.assertion_id: a for a in store.annotations(sid, evaluated_at=now(), known_as_of=cutoff)
                   if spec.interpretation != "recorded" or a.created_at <= cutoff}
    outcomes = [o for o in store.list_outcomes(sid) if o.event.created_at <= cutoff]
    # MERGE/CONFIRM need not create a fact: event.new_fact_id is then null.
    # Match the persisted request candidate, not only newly created fact IDs.
    outcomes_by_candidate = {}
    for outcome in outcomes:
        request = store.get_request(outcome.event.update_id)
        candidate_id = request.candidate.fact_id if request else outcome.event.new_fact_id
        if candidate_id:
            outcomes_by_candidate.setdefault(candidate_id, []).append(outcome)
    decisions = store.decisions(sid, recorded_as_of=cutoff)
    manager = StateMemoryManager(store, policy)
    resolutions = {}
    for a in records:
        fact = a.memory
        key = (fact.subject, fact.predicate, fact.condition)
        if (fact.predicate in policy.single_valued_predicates and fact.modality in {"current_fact", "historical_fact"}
                and key not in resolutions):
            # Caller holds one read snapshot. Use the same evaluator as the graph adapter;
            # no decisions are appended merely for viewing the canvas.
            resolutions[key] = manager.evaluate(TemporalRequest(user_id=sid, subject=fact.subject,
                predicate=fact.predicate, condition=fact.condition, **time_fields(spec)))[0]
    result = {"protocol": "online-memory-v1", "known_as_of": cutoff.isoformat(),
        "items": [{"id": a.assertion_id, "assertion": wire(a),
            "annotation": wire(annotations.get(a.assertion_id)), "source": wire(store.get_episode(a.episode_id)),
            "state_resolution": wire(resolutions.get((a.memory.subject, a.memory.predicate, a.memory.condition)))
                if a.memory.modality in {"current_fact", "historical_fact"} and a.polarity == "affirmed"
                and a.content_status == "explicit" and a.condition_scope != "unknown" else None,
            "storage_actions": wire(outcomes_by_candidate.get(a.memory.fact_id, [])),
            "recorded_state_decisions": wire([d for d in decisions
                if a.assertion_id in {item.assertion_id for item in d.inputs}])} for a in records],
        "note": "断言存在不等于当前有效；当前状态请使用 state 查询，时间路径请使用 graph 查询。"}
    from temporal_memory.api.memory_space import memory_groups
    result["memory_space_version"] = "memory-space-v1"
    result["memories"] = memory_groups(result["items"], store, policy, spec)
    return result
