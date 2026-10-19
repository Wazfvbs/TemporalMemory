"""A stateless evaluation boundary; adapters never receive oracle records."""

from __future__ import annotations

from time import perf_counter
from typing import Literal, Protocol

from pydantic import Field, ValidationError, model_validator

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.data import _check_answer
from temporal_memory.evaluation.inputs import ModelQuery, QueryCase


class CallObservation(StrictRecord):
    call_id: str
    model_id: str
    kind: Literal["chat", "embedding"]
    task: str
    status: Literal["ok", "api_error", "parse_error", "system_error"]
    latency_ms: float = Field(ge=0, allow_inf_nan=False)
    input_count: int = Field(default=1, ge=1)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = None
    cache_hit: bool = False
    error_code: str | None = None


class QueryReply(StrictRecord):
    status: Literal["ok", "not_supported", "api_error", "parse_error", "system_error", "protocol_error"]
    answer_kind: Literal["SCALAR", "INTEGER", "SET", "BOOLEAN", "INTERVAL", "UNKNOWN"] | None = None
    value: object = None
    evidence_event_ids: tuple[str, ...] = ()
    error_code: str | None = None
    calls: tuple[CallObservation, ...] = ()
    explanation: str | None = None
    uncertainty_reason: Literal["insufficient_evidence", "conflicting_evidence", "unresolved_evidence"] | None = None

    @model_validator(mode="after")
    def well_formed_answer(self):
        if self.status == "ok":
            if not _check_answer({"answer_kind": self.answer_kind, "value": self.value}):
                raise ValueError("answer type does not match value")
        elif self.answer_kind is not None or self.value is not None or self.evidence_event_ids:
            raise ValueError("failed/unsupported execution cannot contain a semantic answer")
        if len(self.evidence_event_ids) != len(set(self.evidence_event_ids)):
            raise ValueError("duplicate evidence citations")
        if (self.explanation is None) != (self.uncertainty_reason is None):
            raise ValueError("UNKNOWN explanation and reason must be supplied together")
        if self.explanation is not None and (self.status != "ok" or self.answer_kind != "UNKNOWN"):
            raise ValueError("only a semantic UNKNOWN may have an uncertainty explanation")
        return self


class QueryPrediction(QueryReply):
    query_id: str
    elapsed_ms: float = Field(ge=0, allow_inf_nan=False)


class QueryAdapter(Protocol):
    def answer(self, query: ModelQuery) -> QueryReply: ...


class UnsupportedAdapter:
    """Explicit plumbing probe, never labelled B0/B2/Ours or model output."""
    def answer(self, query: ModelQuery) -> QueryReply:
        return QueryReply(status="not_supported", error_code="no_query_adapter_connected")


def run_queries(cases: tuple[QueryCase, ...], adapter: QueryAdapter) -> tuple[QueryPrediction, ...]:
    if len({case.query_id for case in cases}) != len(cases):
        raise ValueError("duplicate evaluation query IDs")
    predictions = []
    for raw in cases:
        case = QueryCase.model_validate_json(raw.model_dump_json())
        model_input, original_ids = case.model_input()
        started = perf_counter()
        try:
            reply = adapter.answer(model_input)
            reply = QueryReply.model_validate_json(reply.model_dump_json())
            if not set(reply.evidence_event_ids) <= set(original_ids):
                reply = QueryReply(status="protocol_error", error_code="citation_outside_visible_evidence", calls=reply.calls)
            else:
                reply = QueryReply.model_validate(reply.model_dump() | {
                    "evidence_event_ids": tuple(original_ids[item] for item in reply.evidence_event_ids),
                })
        except ValidationError:
            reply = QueryReply(status="parse_error", error_code="invalid_adapter_reply")
        except Exception:
            # Do not echo exceptions that may contain credentials or raw responses.
            reply = QueryReply(status="system_error", error_code="adapter_exception")
        predictions.append(QueryPrediction(**reply.model_dump(), query_id=case.query_id,
                                           elapsed_ms=(perf_counter() - started) * 1000))
    return tuple(predictions)
