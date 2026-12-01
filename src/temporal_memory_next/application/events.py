"""Application event emission kept separate from business decisions."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError

from .contracts import OperationError, RunEvent


class StageFailure(RuntimeError):
    """A failed application step, optionally carrying durable write progress."""

    def __init__(self, error: OperationError, *, result=None):
        super().__init__(error.message)
        self.error = error
        self.result = result


@dataclass
class StageSpan:
    artifact_ids: tuple[str, ...] = ()


class StageRecorder:
    """The application owns step boundaries; transports only persist events."""

    def __init__(self, on_stage=None):
        self.on_stage = on_stage

    def _emit(self, name, status, step_id, *, proposal_id=None, artifact_ids=(), error=None):
        if self.on_stage:
            self.on_stage(name, status, tuple(artifact_ids), step_id=step_id,
                          proposal_id=proposal_id, error=error)

    @contextmanager
    def step(self, name: str, *, proposal_id: str | None = None):
        step_id = f"step-{uuid4().hex}"
        span = StageSpan()
        self._emit(name, "started", step_id, proposal_id=proposal_id)
        try:
            yield span
        except Exception as exc:
            if isinstance(exc, StageFailure):
                failure = exc
            else:
                category = "timeout" if isinstance(exc, TimeoutError) else (
                    "invalid_output" if isinstance(exc, ValidationError) else "failed")
                error = OperationError(code=f"{name}_{category}", stage=name,
                                       message=f"{type(exc).__name__}: {exc}", proposal_id=proposal_id)
                failure = StageFailure(error)
            self._emit(name, "failed", step_id, proposal_id=proposal_id, error=failure.error)
            if failure is exc:
                raise
            raise failure from exc
        else:
            self._emit(name, "completed", step_id, proposal_id=proposal_id, artifact_ids=span.artifact_ids)

    def skip(self, name: str, *, proposal_id: str | None = None, artifact_ids=()):
        self._emit(name, "skipped", f"step-{uuid4().hex}", proposal_id=proposal_id,
                   artifact_ids=artifact_ids)


class EventRecorder:
    def __init__(self, sink=None):
        self.sink = sink
        self._events: list[RunEvent] = []

    def emit(self, run_id: str, sequence: int, stage: str, status: str, *, artifact_ids=(), error=None):
        event = RunEvent(run_id=run_id, sequence=sequence, stage=stage, status=status,
                         occurred_at=datetime.now(timezone.utc), artifact_ids=tuple(artifact_ids), error=error)
        self._events.append(event)
        if self.sink:
            self.sink.append(event)
        return event

    @property
    def events(self) -> tuple[RunEvent, ...]:
        return tuple(self._events)
