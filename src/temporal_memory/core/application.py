"""Application boundary contracts. Orchestration is delivered in later batches."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.core.domain import (
    Assertion, Entity, MemoryVersion, Record, Relation, SourceMessage, Text, validate_quote,
)


class WriteCommand(Record):
    session_id: Text
    idempotency_key: Text
    text: Text
    message_at: AwareDatetime


class QueryCommand(Record):
    session_id: Text
    idempotency_key: Text
    question: Text
    known_as_of: AwareDatetime
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    valid_on: date | None = None
    satisfied_conditions: tuple[Text, ...] = ()
    max_hops: Literal[1, 2] = 2
    # Optional structured hints. A query parser may fill these from question;
    # callers can provide them directly when the UI has already clarified the
    # subject/relation/object. Names are resolved against the frozen snapshot.
    subject: Text | None = None
    relation: Text | None = None
    object: Text | None = None
    target: Text | None = None

    @model_validator(mode="after")
    def date_scope(self):
        if (self.mode == "strict_history") != (self.valid_on is not None):
            raise ValueError("only strict history requires a fact date")
        return self


class MemorySnapshot(Record):
    session_id: Text
    known_as_of: AwareDatetime
    sequence: int = Field(ge=0)
    sources: tuple[SourceMessage, ...] = ()
    entities: tuple[Entity, ...] = ()
    relations: tuple[Relation, ...] = ()
    assertions: tuple[Assertion, ...] = ()
    versions: tuple[MemoryVersion, ...] = ()

    @model_validator(mode="after")
    def scope(self):
        for item in (*self.sources, *self.entities, *self.relations, *self.assertions, *self.versions):
            if item.session_id != self.session_id:
                raise ValueError("cross-session record in snapshot")
        for item in (*self.sources, *self.entities, *self.relations, *self.assertions):
            if item.known_at > self.known_as_of:
                raise ValueError("future evidence in snapshot")
        if any(v.recorded_at > self.known_as_of for v in self.versions):
            raise ValueError("future revision in snapshot")
        return self


class CommitBatch(Record):
    """One atomic proposal, based on a snapshot; not permission to trust the LLM."""
    session_id: Text
    idempotency_key: Text
    expected_sequence: int = Field(ge=0)
    entities: tuple[Entity, ...] = ()
    relations: tuple[Relation, ...] = ()
    assertions: tuple[Assertion, ...] = ()
    versions: tuple[MemoryVersion, ...] = ()

    @model_validator(mode="after")
    def scope(self):
        if any(i.session_id != self.session_id for i in
               (*self.entities, *self.relations, *self.assertions, *self.versions)):
            raise ValueError("cross-session record in commit")
        return self


class EvidenceStep(Record):
    assertion_id: Text
    reversed: bool = False


class EvidencePath(Record):
    steps: tuple[EvidenceStep, ...] = Field(min_length=1, max_length=2)


class EvidenceBundle(Record):
    """Only the selected evidence may cross into answer generation.

    Query execution must separately check time, condition, path connectivity,
    and the evidence budget. This envelope checks provenance and visibility.
    """
    session_id: Text
    known_as_of: AwareDatetime
    sources: tuple[SourceMessage, ...] = ()
    assertions: tuple[Assertion, ...] = ()
    paths: tuple[EvidencePath, ...] = ()

    @model_validator(mode="after")
    def grounded(self):
        sources = {s.source_id: s for s in self.sources}
        ids = {a.assertion_id for a in self.assertions}
        if len(sources) != len(self.sources) or len(ids) != len(self.assertions):
            raise ValueError("duplicate evidence IDs")
        for item in (*self.sources, *self.assertions):
            if item.session_id != self.session_id or item.known_at > self.known_as_of:
                raise ValueError("evidence outside session or knowledge cutoff")
        used_sources = set()
        for assertion in self.assertions:
            source = sources.get(assertion.evidence.source_id)
            if source is None or source.known_at > assertion.known_at:
                raise ValueError("assertion source is missing or not yet known")
            validate_quote(assertion.evidence, source)
            used_sources.add(source.source_id)
        if used_sources != set(sources):
            raise ValueError("unreferenced source in answer evidence")
        if any(step.assertion_id not in ids for path in self.paths for step in path.steps):
            raise ValueError("path references missing evidence")
        return self


class QueryResult(Record):
    status: Literal["answered", "insufficient_evidence", "conflicting", "needs_clarification", "unsupported", "failed"]
    answer: Text | None = None
    evidence: EvidenceBundle
    citation_ids: tuple[Text, ...] = ()
    gaps: tuple[Text, ...] = ()
    clarification: Text | None = None

    @model_validator(mode="after")
    def references(self):
        if self.status == "answered" and (self.answer is None or not self.citation_ids):
            raise ValueError("answered memory query requires an answer and citations")
        if self.status == "needs_clarification" and self.clarification is None:
            raise ValueError("clarification question is required")
        allowed = {a.assertion_id for a in self.evidence.assertions}
        if not set(self.citation_ids) <= allowed:
            raise ValueError("answer cites evidence outside its bundle")
        return self
