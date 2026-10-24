"""Versioned assertion-backed graphs; no synthetic accepted fact revisions."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts.assertions import AssertionRecord
from temporal_memory.contracts.graph import GraphConfig, stable_id
from temporal_memory.contracts.layered import LayeredAssertionRecord
from temporal_memory.contracts.models import Episode, StrictRecord
from temporal_memory.contracts.updates import PolicyConfig
from temporal_memory.contracts.temporal import TemporalAnnotation, TemporalRequest, TemporalResolution, TemporalSupport
from temporal_memory.temporal.annotations import annotate


class StateGraphQuery(StrictRecord):
    version: Literal["state-graph-v1"] = "state-graph-v1"
    user_id: str
    start: str
    target: str | None = None
    mode: Literal["latest_known", "strict_history"]
    known_as_of: AwareDatetime
    evaluated_at: AwareDatetime
    interpretation: Literal["reanalysis", "recorded"]
    reference_at: AwareDatetime | None = None
    valid_on: date | None = None
    satisfied_conditions: frozenset[str] = frozenset()
    predicates: frozenset[str] = frozenset()
    max_hops: Literal[1, 2] = 2
    bidirectional: bool = True
    include_uncertain: bool = True
    max_paths: int = Field(default=100, ge=1, le=1000)
    max_expansions: int = Field(default=10000, ge=1, le=100000)
    fact_budget: int = Field(default=3, ge=1, le=100)
    assertion_budget: int = Field(default=3, ge=1, le=100)
    context_char_budget: int = Field(default=8000, ge=1, le=1000000)

    def for_slot(self, subject, predicate, condition=None):
        return TemporalRequest(user_id=self.user_id, subject=subject, predicate=predicate,
            mode=self.mode, known_as_of=self.known_as_of, evaluated_at=self.evaluated_at,
            interpretation=self.interpretation, reference_at=self.reference_at, valid_on=self.valid_on,
            condition=condition, satisfied_conditions=self.satisfied_conditions)

    @model_validator(mode="after")
    def time_shape(self):
        self.for_slot(self.start, "graph_scope")
        return self


class GraphInput(StrictRecord):
    record: LayeredAssertionRecord | AssertionRecord
    source: Episode
    annotation: TemporalAnnotation | None

    @model_validator(mode="after")
    def source_binding(self):
        # Even inputs without a visible annotation must have intact provenance.
        expected = annotate(self.record, self.source,
                            created_at=self.annotation.created_at if self.annotation else self.record.known_at)
        if self.annotation is not None and self.annotation != expected:
            raise ValueError("graph annotation is altered or bound to another source")
        return self


class StateGraphEdge(StrictRecord):
    edge_id: str
    subject: str
    predicate: str
    object: str
    modality: Literal["fact"] = "fact"
    condition: str | None = None
    state_status: Literal["supported", "unknown", "conflicting", "not_applicable"]
    temporal_status: Literal["supported", "unknown", "conflicting"]
    condition_status: Literal["supported", "unknown"]
    kind: Literal["direct", "derived", "mixed"]
    assertion_ids: tuple[str, ...] = Field(min_length=1)
    supports: tuple[TemporalSupport, ...] = ()
    resolution: TemporalResolution | None = None
    reasons: tuple[str, ...] = ()


class GraphExclusion(StrictRecord):
    assertion_id: str
    reason: str


class GraphTransition(StrictRecord):
    """A source-asserted change, not an accepted-fact SUPERSEDE edge."""
    kind: Literal["asserted_transition"] = "asserted_transition"
    assertion_id: str
    subject: str
    predicate: str
    previous_object: str
    new_object: str
    observed_change_on: date


class StateGraphSnapshot(StrictRecord):
    version: Literal["state-graph-snapshot-v1"] = "state-graph-snapshot-v1"
    query: StateGraphQuery
    policy: PolicyConfig
    config: GraphConfig
    engine_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    inputs: tuple[GraphInput, ...] = ()
    edges: tuple[StateGraphEdge, ...] = ()
    resolutions: tuple[TemporalResolution, ...] = ()
    transitions: tuple[GraphTransition, ...] = ()
    exclusions: tuple[GraphExclusion, ...] = ()

    @model_validator(mode="after")
    def grounded(self):
        by_id = {i.record.assertion_id: i for i in self.inputs}
        if len(by_id) != len(self.inputs) or len({e.edge_id for e in self.edges}) != len(self.edges):
            raise ValueError("duplicate graph inputs or edges")
        for item in self.inputs:
            if (item.record.user_id != self.query.user_id or item.record.known_at > self.query.known_as_of
                    or item.source.user_id != self.query.user_id):
                raise ValueError("graph contains foreign or future evidence")
            if item.annotation and (item.annotation.created_at > self.query.evaluated_at or
                    (self.query.interpretation == "recorded" and item.annotation.created_at > self.query.known_as_of)):
                raise ValueError("graph contains unavailable annotations")
        sources = {}
        for item in self.inputs:
            previous = sources.setdefault(item.source.episode_id, item.source)
            if previous != item.source:
                raise ValueError("graph source ID has inconsistent content")
        for resolution in self.resolutions:
            if (resolution.request.user_id != self.query.user_id
                    or resolution.request.known_as_of != self.query.known_as_of
                    or not set(resolution.assertion_ids) <= by_id.keys()):
                raise ValueError("graph resolution contains foreign or future evidence")
        for edge in self.edges:
            expected_id = stable_id("state-edge", self.query.user_id, edge.subject,
                                    edge.predicate, edge.object, edge.condition or "")
            if edge.edge_id != expected_id or len(set(edge.assertion_ids)) != len(edge.assertion_ids):
                raise ValueError("graph edge identity is inconsistent")
            if not set(edge.assertion_ids) <= by_id.keys():
                raise ValueError("graph edge lacks source assertions")
            for aid in edge.assertion_ids:
                record = by_id[aid].record
                if ((record.memory.subject, record.memory.predicate, record.memory.condition) !=
                        (edge.subject, edge.predicate, edge.condition)):
                    raise ValueError("graph edge dependency is outside its slot")
            if any(s.value != edge.object or not set(s.assertion_ids) <= set(edge.assertion_ids)
                   for s in edge.supports):
                raise ValueError("graph support is outside its edge")
        if any(e.assertion_id not in by_id for e in self.exclusions):
            raise ValueError("graph exclusion lacks evidence")
        for change in self.transitions:
            item = by_id.get(change.assertion_id)
            if item is None or item.annotation is None or (
                    change.subject, change.predicate, change.previous_object, change.new_object,
                    change.observed_change_on) != (item.record.memory.subject, item.record.memory.predicate,
                    item.annotation.previous_object, item.record.memory.object, item.annotation.transition_on):
                raise ValueError("graph transition lacks its annotated source")
        return self


class StateGraphStep(StrictRecord):
    edge_id: str
    from_entity_id: str
    to_entity_id: str
    reversed: bool


class GraphBudgetUsage(StrictRecord):
    fact_count: int = Field(ge=0)
    assertion_count: int = Field(ge=0)
    source_chars: int = Field(ge=0)


class StateGraphPath(StrictRecord):
    steps: tuple[StateGraphStep, ...] = Field(min_length=1, max_length=2)
    status: Literal["supported", "uncertain"]
    temporal_status: Literal["supported", "unknown", "conflicting"]
    condition_status: Literal["supported", "unknown"]
    assertion_ids: tuple[str, ...]
    episode_ids: tuple[str, ...]
    budget: GraphBudgetUsage
    reasons: tuple[str, ...]


class StateGraphAnswer(StrictRecord):
    version: Literal["state-graph-answer-v1"] = "state-graph-answer-v1"
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["evidence_found", "uncertain_evidence", "insufficient_evidence", "search_incomplete"]
    paths: tuple[StateGraphPath, ...] = ()
    budget: GraphBudgetUsage
    expansions: int = Field(ge=0)
    incomplete: bool
    rejected_paths: int = Field(ge=0)
    reasons: tuple[str, ...] = ()
    interpretation: str = "路径仅表示有来源的关联；最新已知关系不证明同时有效、因果或计划已完成。"
