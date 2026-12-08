"""Build a graph view from memory views without creating facts."""

from __future__ import annotations

from hashlib import sha256

from temporal_memory_next.memory.models import MemoryView, context_value

from .contracts import GraphEdge, GraphNode, GraphView


def _id(prefix: str, value: str) -> str:
    return f"{prefix}_{sha256(value.encode('utf-8')).hexdigest()[:16]}"


def entity_node_id(label: str) -> str:
    return _id("entity", label)


def project(records: tuple[MemoryView, ...], *, include_context: bool = True) -> GraphView:
    nodes: dict[str, GraphNode] = {}
    edges: list[GraphEdge] = []
    for record in records:
        content = record.content
        subject_id = _id("entity", content.subject)
        object_id = _id("entity", content.object)
        nodes.setdefault(subject_id, GraphNode(node_id=subject_id, label=content.subject, kind="subject"))
        kind = content.object_type or "entity"
        nodes.setdefault(object_id, GraphNode(node_id=object_id, label=content.object, kind=kind))
        edges.append(GraphEdge(edge_id=_id("edge", record.current_version_id), source=subject_id, target=object_id,
                               relation=content.relation, memory_id=record.memory_id, version_id=record.current_version_id,
                               source_ids=record.supporting_source_ids))
        project_name = context_value(content, "project")
        if include_context and project_name:
            project_id = _id("context", project_name)
            nodes.setdefault(project_id, GraphNode(node_id=project_id, label=project_name, kind="context"))
            edges.append(GraphEdge(edge_id=_id("scope", record.current_version_id), source=subject_id, target=project_id,
                                   relation="context", memory_id=record.memory_id, version_id=record.current_version_id,
                                   source_ids=record.supporting_source_ids, role="browse_context"))
    return GraphView(nodes=tuple(sorted(nodes.values(), key=lambda item: item.node_id)), edges=tuple(edges))
