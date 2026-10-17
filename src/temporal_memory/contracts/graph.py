"""Evidence-bearing graph snapshots and bounded query contracts."""

from __future__ import annotations

import json
from datetime import date
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts.models import Episode, StrictRecord, UpdateAction, UpdateEvent, ValidDateRange
from temporal_memory.contracts.updates import FactRevision


def stable_id(kind: str, *parts: str) -> str:
    return kind + "_" + uuid5(NAMESPACE_URL, json.dumps([kind, *parts], ensure_ascii=False)).hex


class EntityAlias(StrictRecord):
    alias: str
    canonical: str


class GraphConfig(StrictRecord):
    aliases: tuple[EntityAlias, ...] = ()
    version: str = "phase4-explicit-v1"

    @model_validator(mode="after")
    def direct_unique_aliases(self):
        names = [item.alias for item in self.aliases]
        if len(names) != len(set(names)):
            raise ValueError("alias labels must be unique")
        if any(item.canonical in names for item in self.aliases):
            raise ValueError("aliases must point directly to canonical labels, without chains or cycles")
        return self

    def canonical(self, label: str) -> str:
        return next((item.canonical for item in self.aliases if item.alias == label), label)

    def entity_id(self, user_id: str, label: str) -> str:
        return stable_id("entity", user_id, self.canonical(label))


class EntityNode(StrictRecord):
    entity_id: str
    label: str


class FactEdge(StrictRecord):
    edge_id: str
    src_entity_id: str
    dst_entity_id: str
    revision: FactRevision
    sources: tuple[Episode, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def grounded_sources(self):
        ids = [item.episode_id for item in self.sources]
        if len(ids) != len(set(ids)) or self.revision.fact.source_episode_id not in ids:
            raise ValueError("edge must include unique sources and its original fact source")
        original = next(item for item in self.sources if item.episode_id == self.revision.fact.source_episode_id)
        if original.recorded_at != self.revision.fact.recorded_at:
            raise ValueError("fact and original source must share recorded_at")
        if self.revision.written_at < max(original.recorded_at, original.created_at):
            raise ValueError("fact revision cannot precede its source")
        return self


class ReplacementAudit(StrictRecord):
    new_fact_id: str
    old_fact_id: str
    event: UpdateEvent
    source: Episode

    @model_validator(mode="after")
    def approved_replacement(self):
        if (self.event.action is not UpdateAction.SUPERSEDE or not self.event.approved
                or self.event.new_fact_id != self.new_fact_id
                or self.event.affected_fact_ids != (self.old_fact_id,)):
            raise ValueError("replacement audit requires its approved SUPERSEDE event")
        return self


class GraphSnapshot(StrictRecord):
    user_id: str
    known_at: AwareDatetime | None = None
    config: GraphConfig = GraphConfig()
    nodes: tuple[EntityNode, ...] = ()
    edges: tuple[FactEdge, ...] = ()
    replacements: tuple[ReplacementAudit, ...] = ()

    @model_validator(mode="after")
    def consistent_projection(self):
        nodes = {node.entity_id: node for node in self.nodes}
        facts = {edge.revision.fact.fact_id: edge for edge in self.edges}
        if len(nodes) != len(self.nodes) or len(facts) != len(self.edges):
            raise ValueError("graph nodes and facts must be unique")
        edge_ids = [edge.edge_id for edge in self.edges]
        if len(edge_ids) != len(set(edge_ids)):
            raise ValueError("graph edge IDs must be unique")
        used_nodes = set()
        for edge in self.edges:
            fact = edge.revision.fact
            src, dst = self.config.entity_id(self.user_id, fact.subject), self.config.entity_id(self.user_id, fact.object)
            if (edge.edge_id != stable_id("edge", self.user_id, fact.fact_id)
                    or (edge.src_entity_id, edge.dst_entity_id) != (src, dst)):
                raise ValueError("graph edge endpoints must correspond to its fact")
            for entity_id, label in ((src, fact.subject), (dst, fact.object)):
                if entity_id not in nodes or nodes[entity_id].label != self.config.canonical(label):
                    raise ValueError("graph node must match the explicit canonical fact label")
                used_nodes.add(entity_id)
            if any(source.user_id != self.user_id for source in edge.sources):
                raise ValueError("graph sources must belong to its user")
            if self.known_at is not None and edge.revision.written_at > self.known_at:
                raise ValueError("graph cannot include revisions from after known_at")
            if self.known_at is not None and any(max(source.created_at, source.recorded_at) > self.known_at for source in edge.sources):
                raise ValueError("graph cannot include sources from after known_at")
        if used_nodes != set(nodes):
            raise ValueError("graph cannot contain unsupported nodes")
        new_ids = [item.new_fact_id for item in self.replacements]
        if len(new_ids) != len(set(new_ids)):
            raise ValueError("replacement audit must be unique per new fact")
        for item in self.replacements:
            new, old = facts.get(item.new_fact_id), facts.get(item.old_fact_id)
            if (new is None or old is None or new.revision.fact.supersedes_fact_id != item.old_fact_id
                    or item.source.episode_id != new.revision.fact.source_episode_id
                    or item.source not in new.sources or item.source.user_id != self.user_id
                    or (self.known_at is not None and item.event.created_at > self.known_at)):
                raise ValueError("replacement audit must reference stored facts and their source")
        if set(new_ids) != {key for key, edge in facts.items() if edge.revision.fact.supersedes_fact_id is not None}:
            raise ValueError("every replacement fact needs a separate audit link")
        return self


class GraphFilter(StrictRecord):
    mode: Literal["latest", "date", "history"] = "latest"
    day: date | None = None
    satisfied_conditions: frozenset[str] = frozenset()
    include_uncertain: bool = True

    @model_validator(mode="after")
    def explicit_date_mode(self):
        if (self.mode == "date") != (self.day is not None):
            raise ValueError("day is required only in date mode")
        return self


class PathQuery(GraphFilter):
    start: str
    target: str | None = None
    max_hops: Literal[1, 2] = 2
    bidirectional: bool = True
    predicates: frozenset[str] = frozenset()
    max_paths: int = Field(default=100, ge=1, le=1000)
    max_expansions: int = Field(default=10000, ge=1, le=100000)


class PathStep(StrictRecord):
    from_entity_id: str
    to_entity_id: str
    reversed: bool
    edge: FactEdge


class EvidencePath(StrictRecord):
    steps: tuple[PathStep, ...] = Field(min_length=1, max_length=2)
    temporal_state: Literal["certain", "uncertain"]
    condition_state: Literal["certain", "uncertain"]
    state: Literal["certain", "uncertain"]
    common_dates: ValidDateRange
    reasons: tuple[str, ...] = ()


class PathAnswer(StrictRecord):
    query: PathQuery
    user_id: str
    known_at: AwareDatetime | None = None
    graph_config: GraphConfig
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    certain: tuple[EvidencePath, ...] = ()
    uncertain: tuple[EvidencePath, ...] = ()
    status: Literal["evidence_found", "uncertain_evidence", "insufficient_evidence", "search_incomplete"]
    truncated: bool = False
    expansions: int = Field(ge=0)
    interpretation: str = "仅表示来源陈述之间存在关联；不推出因果、实际完成或计划已实现。"
