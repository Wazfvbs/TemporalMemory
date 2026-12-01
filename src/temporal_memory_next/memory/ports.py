"""Persistence required by memory changes, independent of a database engine."""

from typing import Protocol

from .models import CommitResult, MemoryChangeSet


class ChangeCommitter(Protocol):
    def commit(self, change_set: MemoryChangeSet) -> CommitResult:
        """Commit every change atomically, or persist none of them."""
        ...
