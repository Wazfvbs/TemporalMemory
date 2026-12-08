"""Public HTTP views; archived runs retain their original result protocol."""

import json
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter
from temporal_memory_next import __version__

from temporal_memory_next.application.contracts import (
    AnswerResult, EvidenceQualification, OperationError, RunEvent, WriteResult,
)
from temporal_memory_next.graph.contracts import GraphView
from temporal_memory_next.memory.models import MemoryVersion, MemoryView, SourceMessage
from temporal_memory_next.memory.clarifications import Clarification

from .schemas import ApiRecord


class RunResponseBase(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    run_id: str
    session_id: str
    run_state: Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"]
    created_at: datetime
    updated_at: datetime
    events: tuple[RunEvent, ...]


class WriteRunResponse(RunResponseBase):
    run_protocol: Literal["next-runs-v2"] = "next-runs-v2"
    kind: Literal["write"] = "write"
    result: WriteResult | None = None
    error: OperationError | None = None


class QueryRunResponse(RunResponseBase):
    run_protocol: Literal["next-runs-v2"] = "next-runs-v2"
    kind: Literal["query"] = "query"
    result: AnswerResult | None = None
    error: OperationError | None = None


class ResolveRunResponse(RunResponseBase):
    run_protocol: Literal["next-runs-v3"] = "next-runs-v3"
    kind: Literal["resolve"] = "resolve"
    result: Clarification | None = None
    error: OperationError | None = None


class ClarificationListResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    clarifications: tuple[Clarification, ...]


class LegacyRunResponse(RunResponseBase):
    run_state: Literal["queued", "running", "completed", "failed", "interrupted"]
    run_protocol: Literal["next-runs-v1"] = "next-runs-v1"
    kind: Literal["write", "query"]
    result: dict | None = None
    error: str | None = None


CurrentRunResponse = Annotated[WriteRunResponse | QueryRunResponse | ResolveRunResponse, Field(discriminator="kind")]
# A flat union keeps OpenAPI discriminator mappings valid string references.
# Literal protocol/kind fields still discriminate the generated client types.
RunResponse = WriteRunResponse | QueryRunResponse | ResolveRunResponse | LegacyRunResponse
_run_adapter = TypeAdapter(RunResponse)


def run_response(run, events):
    payload = run.model_dump(mode="json", exclude={"request_json", "state"})
    payload.update(run_state=run.state, events=[event.model_dump(mode="json") for event in events])
    return _run_adapter.validate_json(json.dumps(payload, ensure_ascii=False))


class RequestIssue(ApiRecord):
    location: tuple[str | int, ...]
    code: str
    message: str


class ErrorResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    error: OperationError
    issues: tuple[RequestIssue, ...] = ()


class HealthResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    version: str = __version__
    status: Literal["ok"] = "ok"
    backend: Literal["temporal_memory_next"] = "temporal_memory_next"
    database: str
    observation_enabled: bool
    semantic_mode: str


class SessionResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    backend: Literal["temporal_memory_next"] = "temporal_memory_next"


class SessionListResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    sessions: tuple[SessionResponse, ...]


class BrowseResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    read_protocol: Literal["next-read-view-v4"] = "next-read-view-v4"
    known_as_of: datetime | None = None
    valid_on: date | None = None
    records: tuple[MemoryView, ...]
    qualifications: tuple[EvidenceQualification, ...]


class GraphResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    read_protocol: Literal["next-read-view-v4"] = "next-read-view-v4"
    known_as_of: datetime | None = None
    valid_on: date | None = None
    graph: GraphView
    qualifications: tuple[EvidenceQualification, ...]


class SourceResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    source: SourceMessage
    known_as_of: datetime | None = None


class VersionsResponse(ApiRecord):
    api_protocol: Literal["next-api-v1"] = "next-api-v1"
    session_id: str
    memory_id: str
    known_as_of: datetime | None = None
    versions: tuple[MemoryVersion, ...]
