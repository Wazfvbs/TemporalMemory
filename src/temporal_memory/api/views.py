"""Read adapters: use shared temporal services, never browser-side date guesses."""
from temporal_memory.api.contracts import QuerySpec, now
from temporal_memory.api.instrumentation import wire
from temporal_memory.contracts.state_graph import StateGraphQuery
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.graph.state import StateGraphService
from temporal_memory.memory.state import StateMemoryManager


def time_fields(spec):
    return {"mode": spec.mode, "known_as_of": spec.known_as_of, "evaluated_at": now(),
            "interpretation": spec.interpretation, "reference_at": spec.reference_at,
            "valid_on": spec.valid_on, "satisfied_conditions": frozenset(spec.satisfied_conditions)}


def graph_request(sid, spec):
    return StateGraphQuery(user_id=sid, start=spec.subject, target=spec.target,
        predicates=frozenset(spec.predicates), max_hops=spec.max_hops,
        include_uncertain=spec.include_uncertain, fact_budget=spec.fact_budget,
        assertion_budget=spec.assertion_budget, context_char_budget=spec.context_char_budget, **time_fields(spec))


def graph_view(snapshot, *, edge_ids=None, max_edges=100):
    edges = [edge for edge in snapshot.edges if edge_ids is None or edge.edge_id in edge_ids]
    total = len(edges)
    edges = edges[:max_edges]
    labels = sorted({value for edge in edges for value in (edge.subject, edge.object)})
    entity = lambda label: snapshot.config.entity_id(snapshot.query.user_id, label)
    assertion_ids = {aid for edge in edges for aid in edge.assertion_ids}
    return {"protocol": "state-graph-v1", "query": wire(snapshot.query), "engine_sha256": snapshot.engine_sha256,
        "nodes": [{"id": entity(label), "label": label} for label in labels],
        "edges": [{"id": edge.edge_id, "source": entity(edge.subject), "target": entity(edge.object),
                   **wire(edge)} for edge in edges],
        "evidence": wire([i for i in snapshot.inputs if i.record.assertion_id in assertion_ids]),
        "transitions": wire(snapshot.transitions), "exclusions": wire(snapshot.exclusions),
        "incomplete": total > len(edges), "total_edges": total,
        "scope": "visual_audit_not_answer_context"}


def evidence(store, sid, assertion_ids, cutoff):
    records = [a for a in store.assertions(sid, known_at=cutoff) if a.assertion_id in assertion_ids]
    return [{"assertion": wire(a), "source": wire(store.get_episode(a.episode_id))} for a in records]


def execute_query(store, policy, sid, spec, run_id):
    if spec.kind == "state":
        if spec.predicate not in policy.single_valued_predicates:
            # The existing state resolver is deliberately single-valued. Do not coerce a
            # multivalue/preference/plan into one answer or silently mark it as a fact.
            raise ValueError("state_requires_single_valued_predicate_use_graph_or_memories")
        request = TemporalRequest(user_id=sid, subject=spec.subject, predicate=spec.predicate,
                                  condition=spec.condition, **time_fields(spec))
        decision = StateMemoryManager(store, policy, evidence_budget=spec.assertion_budget,
            context_char_budget=spec.context_char_budget).query_state(request, decision_id="online_" + run_id)
        result = decision.resolution
        text = (result.value if result.status == "supported" else
                "存在冲突证据，需要核对。" if result.status == "conflicting" else "UNKNOWN：当前证据不足以确定。")
        return {"kind": "state", "status": result.status, "answer": text,
                "decision": wire(decision), "evidence": evidence(store, sid, result.assertion_ids, spec.known_as_of),
                "gaps": list(result.gaps), "answer_model_used": False}
    snapshot, result = StateGraphService(store, policy).query(graph_request(sid, spec))
    ids = {step.edge_id for path in result.paths for step in path.steps}
    return {"kind": "graph", "status": result.status, "answer":
            "找到有证据的关联路径。" if result.status == "evidence_found" else
            "路径或时间证据不足，请查看信息缺口与不确定性。", "result": wire(result),
            "graph": graph_view(snapshot, edge_ids=ids), "answer_model_used": False}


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
            resolutions[key] = manager._evaluate(TemporalRequest(user_id=sid, subject=fact.subject,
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


def query_draft(store, policy, sid, body):
    """Bounded parser, intentionally no model calls or access to gold/archives."""
    visible = store.assertions(sid, known_at=body.known_as_of)
    labels = sorted({"user"} | {v for a in visible for v in (a.memory.subject, a.memory.object)})
    question = body.question.rstrip("？?。 ")
    known_questions = {"我现在住哪里": "primary_residence", "我现在在哪里居住": "primary_residence",
                       "我的主要办公城市是哪里": "primary_office_city"}
    spec, gaps = None, []
    if question in known_questions and known_questions[question] in policy.single_valued_predicates:
        spec = QuerySpec(predicate=known_questions[question], known_as_of=body.known_as_of)
    elif question in {"我喜欢哪些编程语言", "我喜欢什么语言"} and "likes_language" in policy.multi_valued_predicates:
        spec = QuerySpec(kind="graph", predicates=["likes_language"], max_hops=1, known_as_of=body.known_as_of)
    elif question.startswith("我与") and question.endswith("有什么关联"):
        target = question[2:-5].strip()
        if target in labels:
            spec = QuerySpec(kind="graph", target=target, known_as_of=body.known_as_of)
        else:
            gaps.append("target_not_visible_at_cutoff")
    else:
        gaps.append("unsupported_or_ambiguous_question_use_structured_query")
    return {"protocol": "query-draft-v1", "parser": "bounded-rules-v1", "question": body.question,
            "known_as_of": body.known_as_of.isoformat(), "status": "needs_confirmation" if spec else "needs_input",
            "query": wire(spec), "gaps": gaps, "visible_entities": labels, "model_calls": 0,
            "examples": list(known_questions) + ["我喜欢哪些编程语言", "我与 Python 有什么关联"],
            "note": "只支持展示的明确问法；历史日期、条件和多值检索请编辑结构化参数，不猜测隐含时间。"}
