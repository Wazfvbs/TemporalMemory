"""Rebuildable projections from accepted, versioned SQLite facts only."""

from __future__ import annotations

from datetime import datetime

from temporal_memory.contracts.graph import (
    EntityNode, FactEdge, GraphConfig, GraphSnapshot, ReplacementAudit, stable_id,
)
from temporal_memory.storage import SQLiteStore


class GraphProjector:
    def __init__(self, store: SQLiteStore, config: GraphConfig | None = None):
        self.store = store
        self.config = GraphConfig.model_validate_json((config or GraphConfig()).model_dump_json())

    def refresh(self, user_id: str, *, known_at: datetime | None = None) -> GraphSnapshot:
        """A new snapshot reflects revisions/MERGE sources without a second store."""
        edges, nodes, replacements = [], {}, []
        with self.store.read_snapshot():
            revisions = self.store.list_latest_revisions(user_id, known_at=known_at)
            for revision in revisions:
                fact = revision.fact
                src, dst = (self.config.entity_id(user_id, label) for label in (fact.subject, fact.object))
                for entity_id, label in ((src, fact.subject), (dst, fact.object)):
                    nodes[entity_id] = EntityNode(entity_id=entity_id, label=self.config.canonical(label))
                edges.append(FactEdge(
                    edge_id=stable_id("edge", user_id, fact.fact_id), src_entity_id=src, dst_entity_id=dst,
                    revision=revision, sources=self.store.sources(fact.fact_id, known_at=known_at),
                ))
                if fact.supersedes_fact_id is not None:
                    # The creation revision is immutable and carries the replacing update.
                    creation = self.store.history(fact.fact_id)[0]
                    outcome = self.store.get_outcome(creation.update_id)
                    source = self.store.get_episode(fact.source_episode_id)
                    if outcome is None or source is None:
                        raise ValueError("replacement provenance is missing")
                    replacements.append(ReplacementAudit(
                        new_fact_id=fact.fact_id, old_fact_id=fact.supersedes_fact_id,
                        event=outcome.event, source=source,
                    ))
        return GraphSnapshot(
            user_id=user_id, known_at=known_at, config=self.config,
            nodes=tuple(sorted(nodes.values(), key=lambda item: item.entity_id)),
            edges=tuple(sorted(edges, key=lambda item: item.edge_id)),
            replacements=tuple(sorted(replacements, key=lambda item: item.new_fact_id)),
        )


def to_networkx(snapshot: GraphSnapshot):
    """Return a detached multigraph; changing it cannot change stored evidence."""
    import networkx as nx

    snapshot = GraphSnapshot.model_validate_json(snapshot.model_dump_json())
    graph = nx.MultiDiGraph(user_id=snapshot.user_id, known_at=snapshot.known_at)
    for node in snapshot.nodes:
        graph.add_node(node.entity_id, label=node.label)
    for edge in snapshot.edges:
        graph.add_edge(edge.src_entity_id, edge.dst_entity_id, key=edge.edge_id, evidence=edge)
    # Replacement audit deliberately does not enter the fact traversal graph.
    return graph
