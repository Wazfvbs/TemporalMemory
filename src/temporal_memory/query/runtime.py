"""Application-level query execution helpers used by HTTP adapters.

This module owns read/query orchestration. The legacy API keeps thin
compatibility imports, while QueryService calls this module directly.
"""

from temporal_memory.api.contracts import DraftInput, QuerySpec, now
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


def execute_query(store, policy, sid, spec, run_id, *, ranked_ids=(), relevant_ids=None):
    from temporal_memory.query.catalog import visible_records, read_policy
    policy = read_policy(policy, visible_records(store, sid, spec.known_as_of))
    if spec.kind == "recall":
        from temporal_memory.query.recall import recall
        return recall(store, policy, sid, spec, graph_request(sid, spec), ranked_ids=ranked_ids,
                      relevant_ids=relevant_ids)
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
        # Keep frozen state inputs available when temporal qualification is
        # unknown. The query layer may explain or relax that uncertainty, but
        # it must never manufacture evidence after the fact.
        input_ids = {item.assertion_id for item in decision.inputs}
        # The decision retains every audited input. A factual state answer
        # receives factual witnesses only; plans/hypotheses are separate recall
        # topics and must not block or accompany a current-state answer.
        witnesses = [item for item in evidence(store, sid, set(result.assertion_ids) | input_ids, spec.known_as_of)
                     if item["assertion"]["memory"]["modality"] in {"current_fact", "historical_fact"}]
        return {"kind": "state", "status": result.status, "answer": text,
                "decision": wire(decision), "evidence": witnesses,
                "gaps": list(result.gaps), "answer_model_used": False}
    if relevant_ids is None:
        snapshot, result = StateGraphService(store, policy).query(graph_request(sid, spec))
    else:
        from temporal_memory.reasoning.state_paths import query_paths
        from temporal_memory.graph.state import validate_snapshot
        snapshot = validate_snapshot(StateGraphService(store, policy).project(graph_request(sid, spec)))
        # Eligibility used the full state input. Filter whole qualified edges
        # for traversal only; retain all dependencies and opposite evidence.
        selected = set(relevant_ids)
        snapshot = snapshot.model_copy(update={"edges": tuple(
            e for e in snapshot.edges if selected.intersection(e.assertion_ids))})
        # The source projection was validated above. This local subset is a
        # traversal scope, not an imported/frozen canonical graph snapshot.
        result = query_paths(snapshot, validate=False)
    ids = {step.edge_id for path in result.paths for step in path.steps}
    return {"kind": "graph", "status": result.status, "answer":
            "找到有证据的关联路径。" if result.status == "evidence_found" else
            "路径或时间证据不足，请查看信息缺口与不确定性。", "result": wire(result),
            "graph": graph_view(snapshot, edge_ids=ids), "answer_model_used": False}




def query_draft(store, policy, sid, body):
    """Bounded parser, intentionally no model calls or access to gold/archives."""
    visible = store.assertions(sid, known_at=body.known_as_of)
    labels = sorted({"user"} | {v for a in visible for v in (a.memory.subject, a.memory.object)})
    # Normalize harmless punctuation/whitespace variation before applying the
    # bounded rules. The original question remains in the response as source.
    question = " ".join(body.question.strip().rstrip("？?。！!").split())
    known_questions = {"我现在住哪里": "primary_residence", "我现在在哪里居住": "primary_residence",
                       "我的主要办公城市是哪里": "primary_office_city"}
    spec, gaps = None, []
    if question in known_questions and known_questions[question] in policy.single_valued_predicates:
        spec = QuerySpec(predicate=known_questions[question], known_as_of=body.known_as_of)
    elif ((("喜欢" in question or "偏好" in question) and "编程语言" in question)
          or question in {"我喜欢哪些语言", "我喜欢什么语言", "我喜欢的语言"}) \
            and "likes_language" in policy.multi_valued_predicates:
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
