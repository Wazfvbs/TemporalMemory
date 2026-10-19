"""Serializable inference provenance without credentials or raw prompts."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from temporal_memory.contracts.models import StrictRecord


class ModelInfo(StrictRecord):
    provider: str
    model_id: str
    revision: str | None = None
    is_mock: bool = False


class GenerationSettings(StrictRecord):
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    seed: int | None = 0
    response_mode: Literal["json_schema", "json_object", "prompt_only"] = "json_schema"
    enable_thinking: bool | None = None


class InferenceAttempt(StrictRecord):
    task: str
    prompt_version: str
    schema_sha256: str
    prompt_sha256: str
    response_sha256: str | None = None
    model: ModelInfo
    settings: GenerationSettings
    attempt: int = Field(ge=1)
    status: str
    elapsed_ms: float = Field(ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    validation_field: str | None = None


class RankedMemory(StrictRecord):
    fact_id: str
    score: float = Field(ge=-1, le=1, allow_inf_nan=False)


class RetrievalEvidence(StrictRecord):
    model: ModelInfo
    top_k: int = Field(ge=1)
    query_instruction: str | None = None
    ranking: tuple[RankedMemory, ...]


class ExtractionEvidence(StrictRecord):
    evidence_text: str
    start_expression: str | None = None
    end_expression: str | None = None
    earliest_start: date | None = None
    latest_start: date | None = None
    earliest_end: date | None = None
    latest_end: date | None = None


class FactSnapshot(StrictRecord):
    fact_id: str
    payload_sha256: str
