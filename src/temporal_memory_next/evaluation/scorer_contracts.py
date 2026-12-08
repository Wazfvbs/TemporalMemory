"""Output protocol for independent post-execution scoring."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Capability = Literal["SUPPORTED", "PARTIAL", "NOT_SUPPORTED", "INCOMPATIBLE_PROTOCOL"]
Outcome = Literal["PASS", "FAIL", "ERROR", "NOT_RUN"]


class ScoreRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Metric(ScoreRecord):
    numerator: int = Field(ge=0)
    denominator: int = Field(ge=0)
    value: float | None
    status: Literal["SCORED", "NOT_SCORED"]


class CaseScore(ScoreRecord):
    case_id: str
    capability: Capability | None
    execution: Literal["COMPLETED", "ERROR", "NOT_RUN"]
    outcome: Outcome | None
    scoring_status: Literal["SCORED", "NOT_SCORED"]
    expected_status: str
    evidence_reference_scope: Literal["complete", "partial"]
    observed_status: str | None
    time_mode: Literal["current", "strict_history", "bitemporal"] | None
    checks: dict[str, bool | None]
    missing_checks: list[str]
    metrics: dict[str, Metric]
    best_source_group: list[str] | None
    inadmissible_source_ids: list[str]


class ResourceUsage(ScoreRecord):
    calls: int | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    failed_calls: int | None
    cost: float | None
    currency: str | None
    cost_status: Literal["known", "unknown"]
    case_latency_sample_count: int
    case_latency_p50_ms: float | None
    case_latency_p95_ms: float | None
    call_latency_sample_count: int
    call_latency_p50_ms: float | None
    call_latency_p95_ms: float | None


class EvaluationReport(ScoreRecord):
    protocol: Literal["next-independent-scoring-v1"]
    system: str
    assigned: int
    execution_counts: dict[str, int]
    outcome_counts: dict[str, int]
    capability_counts: dict[Capability, int]
    unlabelled_capabilities: int
    status_counts: dict[str, int]
    unscored_completed: int
    rows: list[CaseScore]
    metrics: dict[str, Metric]
    resources: ResourceUsage
