"""Phase 2 inputs and results; semantic analysis contains no write action."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from temporal_memory.contracts.models import Episode, MemoryFact, UpdateEvent
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.contracts.inference import (
    ExtractionEvidence, FactSnapshot, InferenceAttempt, RetrievalEvidence,
)
from temporal_memory.contracts.assertions import CompatibilityAssessment


class RelationAssessment(StrictRecord):
    fact_id: str = Field(min_length=1)
    relation: Literal["equivalent", "complementary", "different", "contradictory", "unknown"]


class SemanticAnalysis(StrictRecord):
    intent: Literal["assert", "replace", "cancel", "correct"] = "assert"
    retain: bool = True
    uncertain: bool = False
    target_fact_id: str | None = Field(default=None, min_length=1)
    evidence_text: str | None = Field(default=None, min_length=1)
    relations: tuple[RelationAssessment, ...] = ()
    model_version: str = Field(default="mock", min_length=1)
    compatibility: tuple[CompatibilityAssessment, ...] = ()

    @model_validator(mode="after")
    def unique_assessments(self) -> SemanticAnalysis:
        ids = [item.fact_id for item in self.relations]
        if len(ids) != len(set(ids)):
            raise ValueError("only one relation assessment per fact is allowed")
        compatibility_ids = [item.fact_id for item in self.compatibility]
        if len(compatibility_ids) != len(set(compatibility_ids)) or not set(compatibility_ids) <= set(ids):
            raise ValueError("compatibility must uniquely refer to assessed old facts")
        return self


class PolicyConfig(StrictRecord):
    single_valued_predicates: frozenset[str] = frozenset()
    multi_valued_predicates: frozenset[str] = frozenset()
    version: str = Field(default="phase2-conservative-v1", min_length=1)

    @model_validator(mode="after")
    def disjoint_cardinality(self) -> PolicyConfig:
        if self.single_valued_predicates & self.multi_valued_predicates:
            raise ValueError("a predicate cannot be both single-valued and multi-valued")
        return self


class IngestRequest(StrictRecord):
    request_id: str = Field(min_length=1)
    episode: Episode
    candidate: MemoryFact
    analysis: SemanticAnalysis
    processed_at: AwareDatetime
    resolves_request_id: str | None = Field(default=None, min_length=1)
    inference_trace: tuple[InferenceAttempt, ...] = ()
    retrieval_evidence: RetrievalEvidence | None = None
    extraction_evidence: ExtractionEvidence | None = None
    analysis_snapshot: tuple[FactSnapshot, ...] = ()

    @model_validator(mode="after")
    def valid_source_and_clock(self) -> IngestRequest:
        if self.candidate.source_episode_id != self.episode.episode_id:
            raise ValueError("candidate source must match the supplied episode")
        if self.candidate.recorded_at != self.episode.recorded_at:
            raise ValueError("candidate recorded_at must match its source")
        if self.processed_at < max(self.episode.created_at, self.episode.recorded_at):
            raise ValueError("processed_at cannot precede source times")
        if self.candidate.retired_at is not None or self.candidate.supersedes_fact_id is not None:
            raise ValueError("candidate cannot control retirement or replacement links")
        if self.candidate.status != "current":
            raise ValueError("candidate status must be current; the policy sets stored status")
        if self.resolves_request_id == self.request_id:
            raise ValueError("a request cannot resolve itself")
        ids = [item.fact_id for item in self.analysis_snapshot]
        if len(ids) != len(set(ids)):
            raise ValueError("analysis snapshot fact IDs must be unique")
        if self.extraction_evidence is not None and self.extraction_evidence.evidence_text not in self.episode.source_text:
            raise ValueError("extraction evidence must appear in the original source")
        return self


class FactRevision(StrictRecord):
    fact: MemoryFact
    revision: int = Field(ge=1)
    written_at: AwareDatetime
    update_id: str = Field(min_length=1)


class UpdateOutcome(StrictRecord):
    event: UpdateEvent
    accepted_fact_id: str | None = None
    policy_version: str
    policy_config: PolicyConfig

    @model_validator(mode="after")
    def matching_policy_version(self) -> UpdateOutcome:
        if self.policy_version != self.policy_config.version:
            raise ValueError("outcome policy version must match its configuration")
        return self


class PendingMemory(StrictRecord):
    request: IngestRequest
    outcome: UpdateOutcome
