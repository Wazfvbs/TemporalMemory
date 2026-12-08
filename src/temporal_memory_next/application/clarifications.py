"""Inspect deferred proposals and submit one user decision to the memory domain."""

from datetime import datetime, timezone

from temporal_memory_next.memory.clarifications import ClarificationConflict, confirm_change, review_targets
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.temporal.models import QueryTimeScope

from .contracts import OperationError
from .events import StageFailure, StageRecorder


class ClarificationApplication:
    def __init__(self, store, memory):
        self.store, self.memory = store, memory

    def list(self, session_id):
        items = self.store.clarifications(session_id)
        if not any(item.status == "pending" for item in items):
            return items
        snapshot = self.store.read_snapshot(session_id)
        scope = QueryTimeScope(reference_at=datetime.now(timezone.utc))
        result = []
        for item in items:
            if item.status == "pending":
                visible = self.memory.select_write_view(snapshot, item.deferred.proposal, scope)
                item = item.model_copy(update={"candidates": review_targets(item, visible, snapshot)})
            result.append(item)
        return tuple(result)

    def get(self, session_id, proposal_id):
        return self.store.clarification(session_id, proposal_id)

    def resolve(self, session_id, command, run_id, *, on_stage=None):
        pid, resolution = command.proposal_id, command.resolution
        stages = StageRecorder(on_stage)
        now = datetime.now(timezone.utc)
        with stages.step("clarification_decision", proposal_id=pid) as step:
            item = self.get(session_id, pid)
            decision = None
            source = None
            try:
                if item.status != "pending":
                    raise ClarificationConflict("clarification_already_resolved")
                if resolution.action == "confirm":
                    source = SourceMessage(source_id=f"resolution-{run_id}", session_id=session_id,
                                           text=resolution.model_dump_json(), message_at=now, known_at=now)
                    decision = confirm_change(self.memory, item, resolution, self.store.read_snapshot(session_id), source)
            except ClarificationConflict as exc:
                raise self._conflict(exc, pid, "clarification_decision") from exc
            step.artifact_ids = (pid,)
        with stages.step("clarification_commit", proposal_id=pid) as step:
            try:
                result = self.store.finish_clarification(session_id, pid, resolution, decision, source, run_id, now)
            except ClarificationConflict as exc:
                raise self._conflict(exc, pid, "clarification_commit") from exc
            step.artifact_ids = (pid, *result.committed_version_ids)
        return result

    @staticmethod
    def _conflict(cause, proposal_id, stage):
        return StageFailure(OperationError(code="clarification_conflict", message=str(cause),
                                           stage=stage, proposal_id=proposal_id))
