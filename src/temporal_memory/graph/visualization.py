"""Offline HTML export using PyVis data and its bundled vis-network assets."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from temporal_memory.contracts.graph import GraphFilter, GraphSnapshot, PathAnswer
from temporal_memory.reasoning.paths import EvidenceReasoner, assess_edges, selected_edges, snapshot_digest


def export_html(
    snapshot: GraphSnapshot, path: str | Path, *, selection: GraphFilter | None = None,
    answer: PathAnswer | None = None,
) -> Path:
    from jinja2 import ChoiceLoader
    from pyvis.network import Network

    snapshot = GraphSnapshot.model_validate_json(snapshot.model_dump_json())
    if answer is not None:
        answer = PathAnswer.model_validate_json(answer.model_dump_json())
        if answer.snapshot_sha256 != snapshot_digest(snapshot) or EvidenceReasoner(snapshot).query(answer.query) != answer:
            raise ValueError("HTML answer must match this snapshot and its query")
        query_filter = GraphFilter.model_validate(answer.query.model_dump(include=set(GraphFilter.model_fields)))
        if selection is not None and selection != query_filter:
            raise ValueError("HTML selection must match its path answer")
        selection = query_filter
    selection = GraphFilter.model_validate_json((selection or GraphFilter()).model_dump_json())
    edges = selected_edges(snapshot, selection)
    visible = {node_id for edge in edges for node_id in (edge.src_entity_id, edge.dst_entity_id)}
    network = Network(height="620px", width="100%", directed=True, cdn_resources="in_line")
    for node in snapshot.nodes:
        if node.entity_id in visible:
            network.add_node(node.entity_id, label=node.label, title=escape(node.label), shape="dot", size=19,
                             color={"background": "#d9eeea", "border": "#3a807b"}, font={"size": 18, "color": "#163d3a"})
    rows = []
    for edge in edges:
        fact = edge.revision.fact
        assessment = assess_edges((edge,), selection)
        assert assessment is not None
        state = assessment["state"]
        color = "#88949b" if fact.retired_at is not None else "#b57822" if state == "uncertain" else "#287d77"
        plan = "plan" in fact.modality
        title = f"{fact.predicate} · {fact.modality} · {'待核对' if state == 'uncertain' else '确定'}"
        network.add_edge(edge.src_entity_id, edge.dst_entity_id, id=edge.edge_id,
                         label=fact.predicate + (" [计划]" if plan else ""), title=escape(title),
                         color=color, dashes=plan or state == "uncertain", arrows="to", width=2,
                         evidence=edge.model_dump(mode="json"), certainty=state)
        rows.append(dict(edge=edge.model_dump(mode="json"), state=state))
    network.set_options(json.dumps({
        "layout": {"randomSeed": 23, "improvedLayout": True},
        "physics": {"solver": "barnesHut", "barnesHut": {"gravitationalConstant": -5500, "springLength": 190},
                    "stabilization": {"iterations": 150}},
        "edges": {"smooth": {"type": "dynamic"}, "font": {"size": 12, "align": "middle", "strokeWidth": 3}},
        "interaction": {"hover": True, "navigationButtons": False, "keyboard": True},
    }))
    bundled_loader = network.templateEnv.loader
    network.set_template_dir(str(Path(__file__).with_name("templates")), template_file="graph.html")
    network.templateEnv.loader = ChoiceLoader([network.templateEnv.loader, bundled_loader])
    metadata = {
        "user_id": snapshot.user_id, "known_at": snapshot.known_at.isoformat() if snapshot.known_at else "最新系统记录",
        "mode": selection.mode, "day": selection.day.isoformat() if selection.day else None,
        "satisfied_conditions": sorted(selection.satisfied_conditions),
        "node_count": len(visible), "edge_count": len(edges), "audit_count": len(snapshot.replacements),
        "snapshot_sha256": snapshot_digest(snapshot), "config_version": snapshot.config.version,
    }
    html = network.templateEnv.get_template("graph.html").render(
        nodes=network.nodes, edges=network.edges, options=network.options,
        metadata=metadata, records=rows, answer=answer.model_dump(mode="json") if answer else None,
        audit=[item.model_dump(mode="json") for item in snapshot.replacements],
    )
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(html, encoding="utf-8")
    return destination
