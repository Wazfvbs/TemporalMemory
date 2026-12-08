"""Read-only diagnostic wire shapes; artifacts remain heterogeneous JSON."""

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict


class DiagnosticRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


class ArchitectureModule(DiagnosticRecord):
    id: str
    name: str
    description: str


class ArchitectureConnection(DiagnosticRecord):
    source: str
    target: str


class ArchitectureResponse(DiagnosticRecord):
    protocol: Literal["next-architecture-v1"] = "next-architecture-v1"
    kind: Literal["declared_architecture"] = "declared_architecture"
    modules: tuple[ArchitectureModule, ...]
    connections: tuple[ArchitectureConnection, ...]


class ObservationSpan(DiagnosticRecord):
    run_id: str
    span_id: str
    parent_span_id: str | None = None
    trace_id: str
    name: str
    status: Literal["running", "completed", "failed", "incomplete"]
    started_at: str
    ended_at: str | None = None
    duration_ms: float | None = None
    input_ref: str | None = None
    output_ref: str | None = None
    error: str | None = None
    implementation: str | None = None
    model_call: dict[str, Any] | None = None


class ObservationsResponse(DiagnosticRecord):
    protocol: Literal["next-observation-v1"] = "next-observation-v1"
    run_id: str
    run_state: Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"]
    spans: tuple[ObservationSpan, ...] = ()
    export_enabled: bool = False
    phoenix_url: str | None = None
    semantic_mode: str
