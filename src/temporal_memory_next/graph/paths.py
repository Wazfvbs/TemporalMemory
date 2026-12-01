"""Bounded graph traversal returning evidence references only."""

from __future__ import annotations

from collections import defaultdict, deque

from .contracts import EvidencePath, GraphView


def find_paths(graph: GraphView, start: str, target: str | None = None, *, max_hops: int = 2) -> tuple[EvidencePath, ...]:
    if max_hops < 1 or max_hops > 2:
        raise ValueError("max_hops_must_be_between_1_and_2")
    adjacency = defaultdict(list)
    for edge in graph.edges:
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
                         target: str | None = None, max_hops: int = 2):
    """Return paths together with the shared time qualification result."""
    from temporal_memory_next.temporal.qualify import qualify_path

    by_id = {record.current_version_id: record for record in records}
    result = []
    for path in find_paths(graph, start, target, max_hops=max_hops):
        views = tuple(by_id[vid] for vid in path.version_ids if vid in by_id)
        if len(views) != len(path.memory_ids):
            continue
        qualification = qualify_path(tuple(view.content.time for view in views), scope)
        result.append((path, qualification.model_copy(update={
            "source_ids": tuple(dict.fromkeys(sid for view in views for sid in view.supporting_source_ids)),
        })))
    return tuple(result)
