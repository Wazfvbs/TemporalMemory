"""A deferred decision and the user's explicit selection of a memory version."""

from datetime import datetime
from typing import Literal
from collections import defaultdict

from pydantic import Field, model_validator

from temporal_memory_next.temporal.models import QueryTimeScope
from temporal_memory_next.temporal.qualify import knowledge_visible

from .identity import equivalent
from .models import ComparisonResult, DeferredProposal, Record, SourceMessage


class ClarificationTarget(Record):
    memory_id: str
    version_id: str
    expected_version_id: str


class Resolution(Record):
    action: Literal["confirm", "ignore"]
    target_memory_id: str | None = Field(default=None, min_length=1)
    target_version_id: str | None = Field(default=None, min_length=1)
    expected_version_id: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_selection(self):
        targets = (self.target_memory_id, self.target_version_id, self.expected_version_id)
        if self.action == "confirm" and not all(targets):
            raise ValueError("confirmation_requires_target_and_expected_version")
        if self.action == "ignore" and (any(targets) or not (self.reason or "").strip()):
            raise ValueError("ignore_requires_reason_and_no_target")
        return self


class Clarification(Record):
    deferred: DeferredProposal
    candidates: tuple[ClarificationTarget, ...]
    comparison: ComparisonResult
    status: Literal["pending", "confirmed", "ignored"] = "pending"
    resolution: Resolution | None = None
    resolved_at: datetime | None = None
    resolution_run_id: str | None = None
    resolution_source_id: str | None = None
    committed_version_ids: tuple[str, ...] = ()


class ClarificationConflict(ValueError):
    pass


def visible_pending_clarifications(items: tuple[Clarification, ...], sources: tuple[SourceMessage, ...],
                                   cutoff: datetime | None) -> tuple[Clarification, ...]:
    """Project the queue at source knowledge time, hiding later confirmation details."""
    by_id = {source.source_id: source for source in sources}
    pending = []
    for item in items:
        source = by_id.get(item.deferred.proposal.source_id)
        if source is None or not knowledge_visible(source.known_at, cutoff):
            continue
        if item.status == "pending":
            pending.append(item)
        elif item.status == "confirmed":
            resolution_source = by_id.get(item.resolution_source_id)
            if resolution_source is not None and not knowledge_visible(resolution_source.known_at, cutoff):
                pending.append(Clarification(deferred=item.deferred, candidates=item.candidates,
                                             comparison=item.comparison))
    return tuple(pending)


def offered_targets(candidates, snapshot):
    heads = {}
    for version in snapshot.versions:
        previous = heads.get(version.memory_id)
        if previous is None or version.revision > previous.revision:
            heads[version.memory_id] = version
    return tuple(ClarificationTarget(memory_id=view.memory_id, version_id=view.current_version_id,
                                     expected_version_id=heads[view.memory_id].version_id)
                 for view in candidates)


def review_targets(item, visible, snapshot):
    """Refresh only previously offered segments that still have a selectable head."""
    offered = defaultdict(set)
    for candidate in item.candidates:
        offered[candidate.memory_id].add(candidate.version_id)
    selectable = (view for view in visible if offered[view.memory_id].intersection(view.version_ids))
    return offered_targets(selectable, snapshot)


def confirm_change(memory, item, selection, snapshot, decision_source):
    """Re-run M's normal identity and revision rules with the human-selected target."""
    chosen = ClarificationTarget(memory_id=selection.target_memory_id,
                                 version_id=selection.target_version_id,
                                 expected_version_id=selection.expected_version_id)
    if not any(candidate.memory_id == chosen.memory_id for candidate in item.candidates):
        raise ClarificationConflict("clarification_target_not_offered")
    original = item.deferred.proposal
    updates = {"target_memory_id": chosen.memory_id}
    if original.explicit_intent == "correct":
        updates["target_version_id"] = chosen.version_id
    proposal = original.model_copy(update=updates)
    if decision_source.session_id != original.session_id:
        raise ClarificationConflict("clarification_session_mismatch")
    visible = memory.select_write_view(snapshot, proposal, QueryTimeScope(reference_at=decision_source.known_at))
    if chosen not in review_targets(item, visible, snapshot):
        raise ClarificationConflict("clarification_target_changed")
    target = next(view for view in visible if view.current_version_id == chosen.version_id)
    if proposal.explicit_intent in ("correct", "change"):
        relation = "contradictory"
    elif proposal.explicit_intent == "withdraw" or equivalent(proposal.content, target.content):
        relation = "equivalent"
    elif item.comparison.target_memory_id == chosen.memory_id:
        relation = item.comparison.relation
    else:
        raise ClarificationConflict("clarification_identity_unresolved")
    decision = memory.propose_change(
        proposal, visible, ComparisonResult(relation=relation, target_memory_id=chosen.memory_id,
                                           reason="user_selected_target"),
        recorded_at=decision_source.known_at, sources=snapshot.sources, snapshot=snapshot,
    )
    if decision.deferred:
        raise ClarificationConflict(decision.deferred.reason)
    if decision.change_set and any(change.target_memory_id != chosen.memory_id
                                   for change in decision.change_set.changes):
        raise ClarificationConflict("clarification_target_disagreement")
    if decision.change_set:
        # A fact adopted on confirmation depends on both the original claim
        # and the user's later decision. Only the former supports its content.
        bound = decision.change_set.model_copy(update={"decision_source_id": decision_source.source_id})
        return decision.model_copy(update={"change_set": bound})
    return decision
