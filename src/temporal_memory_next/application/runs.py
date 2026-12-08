"""Durable operation orchestration, independent of HTTP and model transport."""

from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from threading import RLock
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.memory.clarifications import Resolution

from .contracts import OperationError, QueryRequest, RunEvent
from .events import StageFailure


TERMINAL = frozenset({"completed", "failed", "interrupted", "cancelled"})


@dataclass(frozen=True)
class WriteCommand:
    text: str
    source_id: str | None = None
    message_at: datetime | None = None
    known_at: datetime | None = None


@dataclass(frozen=True)
class QueryCommand:
    question: str
    reference_at: datetime | None = None
    known_as_of: datetime | None = None
    evidence_budget: dict | None = None


@dataclass(frozen=True)
class ResolveCommand:
    proposal_id: str
    resolution: Resolution


class RunRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    run_id: str
    run_protocol: Literal["next-runs-v1", "next-runs-v2", "next-runs-v3"] = "next-runs-v2"
    session_id: str
    kind: Literal["write", "query", "resolve"]
    state: Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"]
    created_at: datetime
    updated_at: datetime
    request_json: str
    result: dict | None = None
    error: OperationError | str | None = None


class RequestConflict(ValueError):
    pass


class RunStore(Protocol):
    def create_session(self, session_id: str) -> None: ...
    def sessions(self) -> tuple[str, ...]: ...
    def has_session(self, session_id: str) -> bool: ...
    def acquire_owner(self): ...
    def recover(self) -> None: ...
    def claim(self, session_id: str, kind: str, request_json: str, key: str | None) -> tuple[RunRecord, bool]: ...
    def snapshot(self, run_id: str, after: int = 0) -> tuple[RunRecord, tuple[RunEvent, ...]]: ...
    def start(self, run_id: str) -> bool: ...
    def cancel_queued(self, run_id: str) -> None: ...
    def emit(self, run_id: str, stage: str, status: str, *, artifact_ids=(), error=None,
             step_id=None, proposal_id=None) -> RunEvent: ...
    def finish(self, run_id: str, *, result=None, error=None) -> None: ...


class RunCoordinator:
    def __init__(self, *, store: RunStore, write, query, observer=None, clarifications=None):
        self.store, self.write, self.query = store, write, query
        self.observer = observer
        self.clarifications = clarifications
        self._owner = store.acquire_owner()
        try:
            store.recover()
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="next-run")
            self._submission_lock = RLock()
            self._pending = {}
        except BaseException:
            self._owner.close()
            raise

    def close(self):
        self._executor.shutdown(wait=True)
        self._owner.close()
        if self.observer:
            self.observer.close()

    def create_session(self, session_id: str):
        self.store.create_session(session_id)

    def sessions(self):
        return self.store.sessions()

    def has_session(self, session_id):
        return self.store.has_session(session_id)

    def snapshot(self, run_id: str, after: int = 0):
        return self.store.snapshot(run_id, after)

    def cancel(self, run_id: str):
        with self._submission_lock:
            self.store.cancel_queued(run_id)
            future = self._pending.get(run_id)
            if future is not None:
                future.cancel()
        return self.store.snapshot(run_id)

    def submit(self, session_id: str, command: WriteCommand | QueryCommand | ResolveCommand, *, key=None, wait=True):
        kind = "write" if isinstance(command, WriteCommand) else "query"
        command_data = asdict(command)
        if isinstance(command, QueryCommand) and command.evidence_budget is None:
            command_data.pop("evidence_budget")
        protocol = "next-runs-v2"
        if isinstance(command, ResolveCommand):
            if key is None or not key.strip():
                raise ValueError("resolution_requires_idempotency_key")
            kind, protocol = "resolve", "next-runs-v3"
            command_data["resolution"] = command.resolution.model_dump(mode="json")
        payload = json.dumps({"run_protocol": protocol, "command": command_data},
                             sort_keys=True, ensure_ascii=False,
                             default=lambda value: value.astimezone(timezone.utc).isoformat())
        if key is None and isinstance(command, WriteCommand):
            key = command.source_id
        with self._submission_lock:
            run, created = self.store.claim(session_id, kind, payload, key)
            if created:
                future = self._executor.submit(self._execute, run, command)
                self._pending[run.run_id] = future
                future.add_done_callback(lambda _: self._forget_pending(run.run_id))
            else:
                future = self._pending.get(run.run_id)
        if wait and future is not None:
            try:
                future.result()
            except CancelledError:
                pass  # The durable cancellation receipt precedes Future.cancel().
        return self.store.snapshot(run.run_id)

    def _forget_pending(self, run_id):
        with self._submission_lock:
            self._pending.pop(run_id, None)

    def _execute(self, run, command):
        if not self.store.start(run.run_id):
            return
        if self.observer:
            with self.observer.run(run.run_id, run.kind, command) as span:
                self._execute_operation(run, command)
                finished, _ = self.store.snapshot(run.run_id)
                span["output_ref"] = self.observer.artifact(finished.result)
                if finished.state == "failed":
                    span.update(status="failed", error=finished.error.message if isinstance(
                        finished.error, OperationError) else finished.error)
            return
        self._execute_operation(run, command)

    def _execute_operation(self, run, command):
        result_payload = None

        def stage(name, status, artifact_ids=(), **metadata):
            self.store.emit(run.run_id, name, status, artifact_ids=artifact_ids, **metadata)

        try:
            if isinstance(command, WriteCommand):
                source = SourceMessage(
                    session_id=run.session_id, source_id=command.source_id or f"source-{run.run_id}",
                    text=command.text, message_at=command.message_at or run.created_at,
                    known_at=command.known_at or run.created_at,
                )
                result = self.write.remember(source, on_stage=stage)
                result_payload = result.model_dump(mode="json")
            elif isinstance(command, ResolveCommand):
                result = self.clarifications.resolve(run.session_id, command, run.run_id, on_stage=stage)
                result_payload = result.model_dump(mode="json")
            else:
                result = self.query.ask(QueryRequest(
                    session_id=run.session_id, question=command.question,
                    reference_at=command.reference_at or run.created_at, known_as_of=command.known_as_of,
                    evidence_budget=command.evidence_budget,
                ), on_stage=stage)
                result_payload = result.model_dump(mode="json")
            self.store.finish(run.run_id, result=result_payload)
        except StageFailure as exc:
            if exc.result is not None:
                result_payload = exc.result.model_dump(mode="json")
            self.store.finish(run.run_id, result=result_payload, error=exc.error)
        except Exception as exc:
            error = OperationError(code="run_execution_failed", stage="run",
                                   message=f"{type(exc).__name__}: {exc}")
            self.store.finish(run.run_id, result=result_payload, error=error)
