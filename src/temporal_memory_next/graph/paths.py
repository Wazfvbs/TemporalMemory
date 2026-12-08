"""Bounded graph traversal returning evidence references only."""

from __future__ import annotations

from collections import defaultdict, deque

from temporal_memory_next.memory.models import MemoryView, context_value
from temporal_memory_next.temporal.qualify import qualify_path

from .contracts import EvidencePath, GraphView


def expand_recall_neighbors(seeds, pool, *, excluded_entities=(), max_hops: int = 2, max_extra: int = 20,
                            hub_degree_ratio: float = 0.30, hub_degree_min: int = 10) -> tuple[MemoryView, ...]:
    """Expand recall inside a visible pool. Membership does not establish a directed evidence path."""
    if max_hops not in (1, 2):
        raise ValueError("max_hops_must_be_between_1_and_2")
    if max_extra < 0:
        raise ValueError("max_extra_must_be_nonnegative")
    rows = {row.current_version_id: row for row in pool}
    seed_ids = rows.keys() & {row.current_version_id for row in seeds}
    if not seed_ids or not max_extra:
        return ()

    excluded = {"我", *excluded_entities}
    members = defaultdict(set)
    entities = {}
    for version, row in rows.items():
        names = {row.content.subject, row.content.object, context_value(row.content, "project")}
        entities[version] = {name for name in names if name and name not in excluded}
        for name in entities[version]:
            members[name].add(version)
    hub_limit = max(hub_degree_min, int(len(rows) * hub_degree_ratio))

    def neighbors(frontier):
        names = {name for version in frontier for name in entities[version]}
        return {version for name in names if len(members[name]) <= hub_limit for version in members[name]}

    seed_sources = {sid for version in seed_ids for sid in rows[version].supporting_source_ids}
    same_event = {version for version, row in rows.items() if seed_sources.intersection(row.supporting_source_ids)}
    same_event -= seed_ids
    one_hop = neighbors(seed_ids) - seed_ids - same_event
    # Rank each tier by persisted identity, independently of pool or seed order.
    tiers = [same_event, one_hop]
    if max_hops == 2:
        frontier = same_event | one_hop
        tiers.append(neighbors(frontier) - frontier - seed_ids)
    ordered = []
    for tier in tiers:
        versions = sorted(tier, key=lambda v: (rows[v].memory_id, v))
        ordered.extend(rows[v] for v in versions[:max_extra - len(ordered)])
        if len(ordered) == max_extra:
            break
    return tuple(ordered)


def find_paths(graph: GraphView, start: str, target: str | None = None, *, max_hops: int = 2) -> tuple[EvidencePath, ...]:
    if max_hops < 1 or max_hops > 2:
        raise ValueError("max_hops_must_be_between_1_and_2")
    adjacency = defaultdict(list)
    for edge in graph.edges:
        if edge.role == "fact":
            adjacency[edge.source].append(edge)
    paths = []
    queue = deque([(start, (start,), (), (), ())])
    while queue:
        node, nodes, edge_ids, memory_ids, version_ids = queue.popleft()
        if len(edge_ids) >= 1 and (target is None or node == target):
            paths.append(EvidencePath(node_ids=nodes, edge_ids=edge_ids, memory_ids=memory_ids, version_ids=version_ids))
        if len(edge_ids) == max_hops:
            continue
        for edge in adjacency[node]:
            if edge.target in nodes:
                continue
            queue.append((edge.target, (*nodes, edge.target), (*edge_ids, edge.edge_id), (*memory_ids, edge.memory_id), (*version_ids, edge.version_id)))
    return tuple(paths)


def find_qualified_paths(graph: GraphView, records, scope, *, start: str,
                         target: str | None = None, max_hops: int = 2, time_rule=qualify_path):
    """Return paths together with the shared time qualification result."""
    by_id = {record.current_version_id: record for record in records}
    result = []
    for path in find_paths(graph, start, target, max_hops=max_hops):
        views = tuple(by_id[vid] for vid in path.version_ids if vid in by_id)
        if len(views) != len(path.memory_ids):
            continue
        qualification = time_rule(tuple(view.content.time for view in views), scope)
        result.append((path, qualification.model_copy(update={
            "source_ids": tuple(dict.fromkeys(sid for view in views for sid in view.supporting_source_ids)),
        })))
    return tuple(result)
