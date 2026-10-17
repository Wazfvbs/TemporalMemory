"""Bounded evidence traversal with conservative temporal/condition checks."""

from __future__ import annotations

from hashlib import sha256

from temporal_memory.contracts import ValidDateRange
from temporal_memory.contracts.graph import (
    EvidencePath, FactEdge, GraphFilter, GraphSnapshot, PathAnswer, PathQuery, PathStep,
)
from temporal_memory.graph.projection import to_networkx


def snapshot_digest(snapshot: GraphSnapshot) -> str:
    return sha256(snapshot.model_dump_json().encode("utf-8")).hexdigest()


def assess_edges(edges: tuple[FactEdge, ...], selection: GraphFilter):
    """Return None for refuted compatibility; unknown bounds stay unknown."""
    facts = [edge.revision.fact for edge in edges]
    if not facts:
        return None
    if selection.mode == "latest" and any(fact.retired_at is not None for fact in facts):
        return None
    if selection.day is not None and any(fact.contains(selection.day) is False for fact in facts):
        return None
    starts = [fact.valid_from for fact in facts if fact.valid_from is not None]
    ends = [fact.valid_to for fact in facts if fact.valid_to is not None]
    start, end = max(starts, default=None), min(ends, default=None)
    if start is not None and end is not None and start > end:
        return None
    temporal = "certain" if all(fact.valid_from is not None and fact.valid_to is not None for fact in facts) else "uncertain"
    condition = "certain" if all(fact.condition is None or fact.condition in selection.satisfied_conditions for fact in facts) else "uncertain"
    state = "certain" if temporal == condition == "certain" else "uncertain"
    if state == "uncertain" and not selection.include_uncertain:
        return None
    reasons = []
    if temporal == "uncertain":
        reasons.append("unknown_date_boundary")
    if condition == "uncertain":
        reasons.append("condition_not_verified")
    if selection.mode == "latest":
        reasons.append("latest_is_system_knowledge_not_current_validity")
    if any("plan" in fact.modality for fact in facts):
        reasons.append("plan_is_not_completed_action")
    return dict(
        temporal_state=temporal, condition_state=condition, state=state,
        common_dates=ValidDateRange(valid_from=start, valid_to=end), reasons=tuple(reasons),
    )


def selected_edges(snapshot: GraphSnapshot, selection: GraphFilter) -> tuple[FactEdge, ...]:
    snapshot = GraphSnapshot.model_validate_json(snapshot.model_dump_json())
    selection = GraphFilter.model_validate_json(selection.model_dump_json())
    return tuple(edge for edge in snapshot.edges if assess_edges((edge,), selection) is not None)


def _make_path(snapshot: GraphSnapshot, query: PathQuery, steps: tuple[PathStep, ...]) -> EvidencePath:
    if not 1 <= len(steps) <= query.max_hops:
        raise ValueError("path exceeds the query hop bound")
    edges = {edge.edge_id: edge for edge in snapshot.edges}
    current = snapshot.config.entity_id(snapshot.user_id, query.start)
    visited = {current}
    for step in steps:
        edge = edges.get(step.edge.edge_id)
        if edge is None or edge != step.edge:
            raise ValueError("path contains missing or altered evidence")
        if query.predicates and edge.revision.fact.predicate not in query.predicates:
            raise ValueError("path predicate is outside the query filter")
        if step.reversed and not query.bidirectional:
            raise ValueError("reverse traversal is not allowed")
        expected = (edge.dst_entity_id, edge.src_entity_id) if step.reversed else (edge.src_entity_id, edge.dst_entity_id)
        if expected != (step.from_entity_id, step.to_entity_id) or step.from_entity_id != current:
            raise ValueError("path steps must preserve fact direction and connectivity")
        current = step.to_entity_id
        if current in visited:
            raise ValueError("evidence paths must be simple, without cycles")
        visited.add(current)
    if query.target is not None and current != snapshot.config.entity_id(snapshot.user_id, query.target):
        raise ValueError("path does not reach the requested target")
    assessment = assess_edges(tuple(step.edge for step in steps), query)
    if assessment is None:
        raise ValueError("path is outside the temporal or condition selection")
    return EvidencePath(steps=steps, **assessment)


def validate_path(snapshot: GraphSnapshot, query: PathQuery, path: EvidencePath) -> EvidencePath:
    """Recheck imported evidence, traversal and claimed certainty against a snapshot."""
    snapshot = GraphSnapshot.model_validate_json(snapshot.model_dump_json())
    query = PathQuery.model_validate_json(query.model_dump_json())
    path = EvidencePath.model_validate_json(path.model_dump_json())
    expected = _make_path(snapshot, query, path.steps)
    if path != expected:
        raise ValueError("path certainty or time range does not match its evidence")
    return path


class EvidenceReasoner:
    def __init__(self, snapshot: GraphSnapshot):
        self.snapshot = GraphSnapshot.model_validate_json(snapshot.model_dump_json())
        self._graph = to_networkx(self.snapshot)

    def query(self, query: PathQuery) -> PathAnswer:
        query = PathQuery.model_validate_json(query.model_dump_json())
        snapshot = self.snapshot
        start = snapshot.config.entity_id(snapshot.user_id, query.start)
        target = snapshot.config.entity_id(snapshot.user_id, query.target) if query.target is not None else None
        certain, uncertain = [], []
        expansions, truncated = 0, False

        def neighbours(node):
            result = []
            for src, dst, key, data in self._graph.out_edges(node, keys=True, data=True):
                result.append((key, False, src, dst, data["evidence"]))
            if query.bidirectional:
                for src, dst, key, data in self._graph.in_edges(node, keys=True, data=True):
                    result.append((key, True, dst, src, data["evidence"]))
            return sorted(result, key=lambda item: (item[0], item[1]))

        def walk(node, steps, visited):
            nonlocal expansions, truncated
            for _, reverse, src, dst, edge in neighbours(node):
                if expansions >= query.max_expansions:
                    truncated = True
                    return
                expansions += 1
                if dst in visited or (query.predicates and edge.revision.fact.predicate not in query.predicates):
                    continue
                combined = steps + (PathStep(from_entity_id=src, to_entity_id=dst, reversed=reverse, edge=edge),)
                assessment = assess_edges(tuple(step.edge for step in combined), query)
                if assessment is None:
                    continue
                if target is None or dst == target:
                    if len(certain) + len(uncertain) >= query.max_paths:
                        truncated = True
                        return
                    path = _make_path(snapshot, query, combined)
                    (certain if path.state == "certain" else uncertain).append(path)
                if len(combined) < query.max_hops and dst != target:
                    walk(dst, combined, visited | {dst})
                    if truncated:
                        return

        if start in self._graph and (target is None or target in self._graph):
            walk(start, (), {start})
        status = ("evidence_found" if certain else "uncertain_evidence" if uncertain else
                  "search_incomplete" if truncated else "insufficient_evidence")
        return PathAnswer(
            query=query, user_id=snapshot.user_id, known_at=snapshot.known_at, graph_config=snapshot.config,
            snapshot_sha256=snapshot_digest(snapshot), certain=tuple(certain), uncertain=tuple(uncertain),
            status=status, expansions=expansions, truncated=truncated,
        )
