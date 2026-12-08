"""Application input/output contracts shared by the independent backend."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from temporal_memory_next.memory.models import CommitResult, MemoryChange, MemoryView, SourceMessage, DeferredProposal, MemoryProposal, ComparisonResult
from temporal_memory_next.retrieval.contracts import Coverage, QueryNeed, QueryBinding
from temporal_memory_next.graph.contracts import EvidencePath, GraphView
from temporal_memory_next.semantic.contracts import AnswerDraft


class ApplicationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class OperationError(ApplicationRecord):
    code: str
    stage: str
    message: str
    proposal_id: str | None = None


class ProposalProgress(ApplicationRecord):
    proposal_id: str
    status: Literal["committed", "failed", "pending", "needs_clarification", "already_supported"]


class WriteResult(ApplicationRecord):
    write_protocol: Literal["next-write-v3", "next-write-v4"] = "next-write-v4"
    status: Literal["completed", "partial", "needs_clarification", "incomplete"] = "completed"
    source: SourceMessage
    source_saved: bool = True
    changes: tuple[MemoryChange, ...] = ()
    commits: tuple[CommitResult, ...] = ()
    warnings: tuple[str, ...] = ()
    deferred: tuple[DeferredProposal, ...] = ()
    proposals: tuple[MemoryProposal, ...] = ()
    comparisons: tuple[ComparisonResult, ...] = ()
    pending_proposal_ids: tuple[str, ...] = ()
    proposal_progress: tuple[ProposalProgress, ...] = ()


class EvidenceBudget(ApplicationRecord):
    max_versions: int = Field(default=128, ge=1)
    max_sources: int = Field(default=256, ge=1)
    max_source_chars: int = Field(default=32768, ge=1)
    max_model_tokens: int = Field(default=131072, ge=1)


class QueryRequest(ApplicationRecord):
    session_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    reference_at: datetime
    known_as_of: datetime | None = None
    evidence_budget: EvidenceBudget | None = None


class EvidenceUsage(ApplicationRecord):
    fact_count: int = 0
    memory_count: int = 0
    provenance_source_count: int = 0
    source_char_count: int = 0
    version_count: int = 0
    input_token_bound: int | None = None
    reserved_output_tokens: int | None = None


class EvidencePage(ApplicationRecord):
    snapshot_id: str
    number: int = Field(ge=1)
    total_pages: int = Field(ge=1)
    eligible_facts: int = Field(ge=0)
    omitted_versions: tuple[str, ...] = ()
    next_cursor: str | None = None


class EvidencePackage(ApplicationRecord):
    evidence_protocol: Literal["next-evidence-v5", "next-evidence-v6", "next-evidence-v7"] = "next-evidence-v7"
    provenance_sources: tuple[SourceMessage, ...] = ()
    usage: EvidenceUsage = Field(default_factory=EvidenceUsage)
    read_protocol: Literal["next-read-view-v2", "next-read-view-v3", "next-read-view-v4"] = "next-read-view-v4"
    known_as_of: datetime | None = None
    records: tuple[MemoryView, ...] = ()
    budget: EvidenceBudget | None = None
    page: EvidencePage | None = None
    identity_dependencies: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    witnesses: tuple[MemoryView, ...] = ()
    qualifications: tuple["EvidenceQualification", ...] = ()
    paths: tuple[EvidencePath, ...] = ()
    path_qualifications: tuple["PathQualification", ...] = ()
    coverage: Coverage
    status: Literal["supported", "partial", "unknown", "conflicting", "unsupported", "needs_clarification"]
    gaps: tuple[str, ...] = ()


class EvidenceQualification(ApplicationRecord):
    version_id: str
    memory_id: str
    status: str
    reason: str
    source_ids: tuple[str, ...] = ()


class PathQualification(ApplicationRecord):
    version_ids: tuple[str, ...]
    edge_ids: tuple[str, ...]
    memory_ids: tuple[str, ...]
    status: str
    reason: str
    source_ids: tuple[str, ...] = ()


class AnswerResult(ApplicationRecord):
    query_need: QueryNeed | None = None
    query_binding: QueryBinding | None = None
    answer_draft: AnswerDraft | None = None
    answer_mode: Literal["model", "fallback", "clarification"] = "model"
    answer_error: str | None = None
    version_citations: tuple[str, ...] = ()
    question: str
    text: str
    status: Literal["supported", "partial", "unknown", "conflicting", "unsupported", "needs_clarification"]
    memory_citations: tuple[str, ...] = ()
    source_citations: tuple[str, ...] = ()
    evidence: EvidencePackage


class BrowseRequest(ApplicationRecord):
    session_id: str = Field(min_length=1)
    known_as_of: datetime | None = None
    valid_on: date | None = None


class BrowseResult(ApplicationRecord):
    read_protocol: Literal["next-read-view-v4"] = "next-read-view-v4"
    records: tuple[MemoryView, ...] = ()
    qualifications: tuple[EvidenceQualification, ...] = ()


class GraphBrowseResult(ApplicationRecord):
    read_protocol: Literal["next-read-view-v4"] = "next-read-view-v4"
    graph: GraphView
    qualifications: tuple[EvidenceQualification, ...] = ()
    known_as_of: datetime | None = None
    valid_on: date | None = None


class RunEvent(ApplicationRecord):
    event_protocol: Literal["next-events-v1", "next-events-v2"] = "next-events-v2"
    run_id: str
    sequence: int = Field(ge=1)
    step_id: str | None = None
    proposal_id: str | None = None
    stage: str
    status: Literal["started", "completed", "failed", "skipped"]
    occurred_at: datetime
    artifact_ids: tuple[str, ...] = ()
    error: OperationError | str | None = None
