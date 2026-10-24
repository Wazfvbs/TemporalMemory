"""Bounded, evidence-budgeted graph traversal for shared temporal semantics."""

from hashlib import sha256
from datetime import date, datetime
import json

from temporal_memory.contracts.state_graph import (
    GraphBudgetUsage, StateGraphAnswer, StateGraphPath, StateGraphStep,
)


def graph_payload(record):
    """Canonical JSON data: unordered configuration sets must survive replay."""
    def normalize(value):
        if isinstance(value, dict):
            # Raw model JSON is source evidence: preserve dictionary insertion
            # order because the existing assertion hash uses its original dump.
            # The snapshot digest sorts keys on a separate serialized copy.
            return {k: normalize(v) for k, v in value.items()}
        if isinstance(value, (set, frozenset)):
            return sorted((normalize(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
        if isinstance(value, (tuple, list)):
            return [normalize(v) for v in value]
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return value
    return normalize(record.model_dump(mode="python"))


def snapshot_digest(snapshot):
    return sha256(json.dumps(graph_payload(snapshot), ensure_ascii=False, sort_keys=True,
                            separators=(",", ":")).encode()).hexdigest()


def _usage(snapshot, edge_ids):
    edges = {e.edge_id: e for e in snapshot.edges}
    inputs = {i.record.assertion_id: i for i in snapshot.inputs}
    ids = {aid for eid in edge_ids for aid in edges[eid].assertion_ids}
    sources = {inputs[aid].source.episode_id: inputs[aid].source for aid in ids}
    return GraphBudgetUsage(fact_count=len(edge_ids), assertion_count=len(ids),
                            source_chars=sum(len(s.source_text) for s in sources.values()))


def _fits(usage, query):
    return (usage.fact_count <= query.fact_budget and usage.assertion_count <= query.assertion_budget
            and usage.source_chars <= query.context_char_budget)


def _path(snapshot, steps):
    by_id = {e.edge_id: e for e in snapshot.edges}
    edges = [by_id[s.edge_id] for s in steps]
    query = snapshot.query
    temporal = ("conflicting" if any(e.temporal_status == "conflicting" for e in edges) else
                "supported" if all(e.temporal_status == "supported" for e in edges) else "unknown")
    condition = "supported" if all(e.condition_status == "supported" for e in edges) else "unknown"
    reasons = list(dict.fromkeys(reason for e in edges for reason in e.reasons))
    # Strict paths are evaluated at one common date. Latest observations never
    # manufacture an interval intersection or simultaneous world-state claim.
    if query.mode == "latest_known":
        temporal = "conflicting" if temporal == "conflicting" else "unknown"
        reasons.append("latest_path_is_epistemic_association_not_simultaneous_validity")
    ids = tuple(sorted({aid for e in edges for aid in e.assertion_ids}))
    inputs = {i.record.assertion_id: i for i in snapshot.inputs}
    return StateGraphPath(steps=steps,
        status="supported" if temporal == condition == "supported" else "uncertain",
        temporal_status=temporal, condition_status=condition, assertion_ids=ids,
        episode_ids=tuple(sorted({inputs[aid].record.episode_id for aid in ids})),
        budget=_usage(snapshot, {s.edge_id for s in steps}), reasons=tuple(dict.fromkeys(reasons)))


def query_paths(snapshot, *, validate=True):
    """Simple paths, original direction retained, at most two factual edges.

    Budget applies to the UNION of returned paths, including derived dependencies.
    The full snapshot is audit input, not additional uncharged answer context.
    """
    from temporal_memory.graph.state import validate_snapshot
    import networkx as nx

    if validate:
        snapshot = validate_snapshot(snapshot)
    query, config = snapshot.query, snapshot.config
    graph = nx.MultiDiGraph()
    for edge in snapshot.edges:
        graph.add_edge(config.entity_id(query.user_id, edge.subject),
                       config.entity_id(query.user_id, edge.object), key=edge.edge_id)
    start = config.entity_id(query.user_id, query.start)
    target = config.entity_id(query.user_id, query.target) if query.target else None
    candidates, expansions, incomplete = [], 0, False

    def walk(node, steps, visited):
        nonlocal expansions, incomplete
        neighbors = [(eid, False, src, dst) for src, dst, eid in graph.out_edges(node, keys=True)]
        if query.bidirectional:
            neighbors += [(eid, True, dst, src) for src, dst, eid in graph.in_edges(node, keys=True)]
        for eid, reverse, src, dst in sorted(neighbors):
            if expansions >= query.max_expansions:
                incomplete = True
                return
            expansions += 1
            if dst in visited:
                continue
            combined = steps + (StateGraphStep(edge_id=eid, from_entity_id=src,
                                              to_entity_id=dst, reversed=reverse),)
            path = _path(snapshot, combined)
            if path.status == "uncertain" and not query.include_uncertain:
                continue
            if target is None or dst == target:
                if len(candidates) >= query.max_paths:
                    incomplete = True
                    return
                candidates.append(path)
            if len(combined) < query.max_hops and dst != target:
                walk(dst, combined, visited | {dst})
                if incomplete:
                    return

    if start in graph and (target is None or target in graph) and start != target:
        walk(start, (), {start})
    selected, edge_ids, rejected = [], set(), 0
    for path in sorted(candidates, key=lambda p: (p.status != "supported", len(p.steps),
                                                tuple((s.edge_id, s.reversed) for s in p.steps))):
        proposed = edge_ids | {s.edge_id for s in path.steps}
        if not _fits(_usage(snapshot, proposed), query):
            rejected += 1
            continue
        selected.append(path)
        edge_ids = proposed
    reasons = []
    if incomplete:
        reasons.append("search_limit_reached")
    if rejected:
        incomplete = True
        reasons.append("answer_evidence_budget_exceeded")
    if any("evidence_budget_exceeded" in r.gaps for r in snapshot.resolutions):
        incomplete = True
        reasons.append("state_evidence_budget_exceeded")
    # A slot suppressed by the state budget is represented by input exclusions.
    if not selected:
        reasons.append("no_returnable_path")
    status = ("search_incomplete" if incomplete else
              "evidence_found" if any(p.status == "supported" for p in selected) else
              "uncertain_evidence" if selected else "insufficient_evidence")
    return StateGraphAnswer(snapshot_sha256=snapshot_digest(snapshot),
        status=status, paths=tuple(selected), budget=_usage(snapshot, edge_ids),
        expansions=expansions, incomplete=incomplete, rejected_paths=rejected, reasons=tuple(reasons))


def validate_answer(snapshot, answer):
    answer = StateGraphAnswer.model_validate_json(answer.model_dump_json())
    if query_paths(snapshot) != answer:
        raise ValueError("graph paths, budgets or source references were altered")
    return answer
