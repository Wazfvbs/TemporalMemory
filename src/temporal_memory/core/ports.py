"""Replaceable I/O boundaries. No adapters are constructed on import."""
from __future__ import annotations

from typing import Literal, Protocol

from pydantic import AwareDatetime, Field

from temporal_memory.core.application import CommitBatch, MemorySnapshot
from temporal_memory.core.domain import Record, SourceMessage, Text


class ModelRequest(Record):
    task: Literal["extract", "resolve", "compare", "parse_query", "answer"]
    prompt_version: Text
    instruction: Text
    input_json: Text
    output_schema_json: Text
    max_output_tokens: int = Field(ge=1)


class ModelReply(Record):
    content: str  # Empty/truncated responses must remain available for diagnostics.
    model_id: Text
    finish_reason: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    elapsed_ms: float = Field(ge=0)


class ModelPort(Protocol):
    def generate(self, request: ModelRequest) -> ModelReply: ...


class EmbeddingPort(Protocol):
    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]: ...


class ConcurrentWriteError(RuntimeError):
    """Snapshot is stale: reread before deciding, never replay a blind overwrite."""


class IdempotencyConflict(RuntimeError):
    """A key already belongs to a different payload."""


class RepositoryPort(Protocol):
    def get_source(self, source_id: str) -> SourceMessage | None: ...

    def committed(self, session_id: str, idempotency_key: str) -> CommitBatch | None: ...

    def save_call(self, source_id: str, call: ModelCallRecord) -> None:
        """Append raw request/reply or failure, separately from memory commits."""
        ...

    def save_source(self, source: SourceMessage) -> None:
        """Commit raw input independently; same ID with different bytes is rejected."""
        ...

    def snapshot(self, session_id: str, known_as_of: AwareDatetime) -> MemorySnapshot:
        """Return a consistent, cutoff-filtered view, including visible entity metadata."""
        ...

    def commit(self, batch: CommitBatch) -> int:
        """Validate references and quotes against persisted sources, then commit atomically.

        Check idempotency before expected_sequence: identical retries return the
        original sequence; mismatched payloads fail. New commits reject stale
        sequences and never update/delete old assertions or memory revisions.
        No model or network calls may occur inside this operation.
        """
        ...


class StageEvent(Record):
    stage: Text
    status: Literal["started", "completed", "failed", "skipped"]
    occurred_at: AwareDatetime
    artifact_ref: Text | None = None


class EventPort(Protocol):
    def append(self, run_id: str, event: StageEvent) -> int:
        """Persist event and assign its monotonically increasing per-run sequence.

        Storage-completed events can only be emitted after a successful commit.
        The application emits semantic stages; adapters handle SSE and replay.
        """
        ...


class ModelFailure(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False):
        self.code, self.retryable = code, retryable
        super().__init__(code)


class ModelCallRecord(Record):
    call_id: Text
    attempt: int = Field(ge=1)
    request: ModelRequest
    reply: ModelReply | None = None
    status: Text
    recorded_at: AwareDatetime
