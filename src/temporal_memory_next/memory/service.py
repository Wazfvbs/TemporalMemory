"""Memory domain service with a single change-producing boundary."""

from __future__ import annotations

from datetime import datetime

from temporal_memory_next.temporal.models import QueryTimeScope

from .changes import propose_change, needs_comparison
from .models import CommitResult, MemoryChangeSet, MemoryProposal, MemorySnapshot, MemoryView, ComparisonResult, MemoryDecision, SourceMessage
from .ports import ChangeCommitter
from .views import select_views


class MemoryService:
    needs_comparison = staticmethod(needs_comparison)

    def propose_change(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...],
                       comparison: ComparisonResult, *, recorded_at: datetime, complete=True,
                       sources: tuple[SourceMessage, ...] = ()) -> MemoryDecision:
        return propose_change(proposal, candidates, comparison, recorded_at=recorded_at, complete=complete, sources=sources)

    def apply_change(self, change_set: MemoryChangeSet, store: ChangeCommitter) -> CommitResult:
        return store.commit(change_set)

    def select_view(self, snapshot: MemorySnapshot, scope: QueryTimeScope) -> tuple[MemoryView, ...]:
        return select_views(snapshot, scope)
