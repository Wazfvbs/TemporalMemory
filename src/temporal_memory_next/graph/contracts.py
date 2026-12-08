"""Graph read models derived from committed memories."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class GraphRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class GraphNode(GraphRecord):
    node_id: str
    label: str
    kind: str = "entity"


class GraphEdge(GraphRecord):
    edge_id: str
    source: str
    target: str
    relation: str
    memory_id: str
    version_id: str
    source_ids: tuple[str, ...] = ()
    role: Literal["fact", "browse_context"] = "fact"

    @model_validator(mode="before")
    @classmethod
    def legacy_scope_edge(cls, value):
        if isinstance(value, dict) and "role" not in value and str(value.get("edge_id", "")).startswith("scope_"):
            return {**value, "role": "browse_context"}
        return value


class GraphView(GraphRecord):
    nodes: tuple[GraphNode, ...] = ()
    edges: tuple[GraphEdge, ...] = ()


class EvidencePath(GraphRecord):
    node_ids: tuple[str, ...] = Field(min_length=2, max_length=3)
    edge_ids: tuple[str, ...] = Field(min_length=1, max_length=2)
    memory_ids: tuple[str, ...] = Field(min_length=1, max_length=2)
    version_ids: tuple[str, ...] = Field(min_length=1, max_length=2)
