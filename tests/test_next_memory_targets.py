"""Decision-level checks for independent facts and addressed withdrawals."""

from datetime import date, datetime, timezone

import pytest

from temporal_memory_next.memory.changes import needs_comparison, propose_change
from temporal_memory_next.memory.models import (
    ComparisonResult, MemoryContent, MemoryProposal, MemoryView, SourceQuote,
)
from temporal_memory_next.temporal.models import TargetTime, TimeAnnotation


NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
TRIP = MemoryContent(subject="我", relation="出差到", object="武汉", modality="plan")


def view(memory_id, content):
    return MemoryView(memory_id=memory_id, content=content, current_version_id=f"{memory_id}-v1", recorded_at=NOW)


def proposal(content, *, text="取消我去武汉出差的计划。", intent="withdraw", target=None):
    return MemoryProposal(
        proposal_id="msg3:p0", session_id="trips", content=content, source_id="msg3",
        evidence=SourceQuote(source_id="msg3", start=0, end=len(text), text=text),
        raw_text=text, explicit_intent=intent, target_memory_id=target,
    )


def test_withdraw_one_of_two_trips_without_semantic_comparison():
    candidates = (view("suzhou", TRIP.model_copy(update={"object": "苏州"})), view("wuhan", TRIP))
    withdrawal = proposal(TRIP)
    assert not needs_comparison(withdrawal, candidates)
    result = propose_change(withdrawal, candidates, ComparisonResult(), recorded_at=NOW)
    change, = result.change_set.changes
    assert (change.kind, change.target_memory_id) == ("withdraw", "wuhan")
    assert change.proposal.evidence == withdrawal.evidence


@pytest.mark.parametrize("difference", [
    {"object": "苏州"}, {"condition": "收到邀请"}, {"context": (("project", "潮汐"),)},
    {"modality": "fact"}, {"polarity": "negated"},
    {"target_time": TargetTime(expression="下个月")},
    {"time": TimeAnnotation(valid_from=date(2026, 11, 1))},
])
def test_model_cannot_withdraw_a_different_assertion_even_with_one_candidate(difference):
    candidate = view("other", TRIP.model_copy(update=difference))
    recommendation = ComparisonResult(relation="equivalent", same_identity=True, target_memory_id="other")
    withdrawal = proposal(TRIP)
    assert needs_comparison(withdrawal, (candidate,))
    result = propose_change(withdrawal, (candidate,), recommendation, recorded_at=NOW)
    assert result.deferred.reason == "withdraw_target_not_equivalent"
    assert result.deferred.proposal == withdrawal and result.change_set is None


def test_equivalent_relation_alias_requires_semantic_support_before_withdrawal():
    withdrawal = proposal(TRIP.model_copy(update={"relation": "前往出差"}))
    candidates = (view("wuhan", TRIP),)
    assert needs_comparison(withdrawal, candidates)
    suggested = ComparisonResult(relation="equivalent", target_memory_id="wuhan", same_identity=True)
    result = propose_change(withdrawal, candidates, suggested, recorded_at=NOW)
    assert result.change_set.changes[0].target_memory_id == "wuhan"
    unresolved = propose_change(withdrawal, candidates, suggested.model_copy(update={"relation": "compatible"}),
                                recorded_at=NOW)
    assert unresolved.deferred.reason == "withdraw_target_not_equivalent"


def test_exact_withdrawal_preserves_truncation_and_target_checks():
    candidates = (view("wuhan", TRIP), view("suzhou", TRIP.model_copy(update={"object": "苏州"})))
    matched = proposal(TRIP, target="wuhan")
    checks = [
        (matched, ComparisonResult(), False, "change_candidate_scope_truncated"),
        (proposal(TRIP, target="missing"), ComparisonResult(), True, "target_outside_candidates"),
        (matched, ComparisonResult(target_memory_id="suzhou"), True, "target_disagreement"),
        (proposal(TRIP, target="suzhou"), ComparisonResult(), True, "withdraw_target_not_equivalent"),
    ]
    for withdrawal, recommendation, complete, reason in checks:
        result = propose_change(withdrawal, candidates, recommendation, recorded_at=NOW, complete=complete)
        assert result.deferred.reason == reason
        assert result.change_set is None


def test_duplicate_exact_withdrawal_targets_require_explicit_disambiguation():
    candidates = (view("first", TRIP), view("second", TRIP))
    suggested = ComparisonResult(relation="equivalent", same_identity=True, target_memory_id="first")
    ambiguous = propose_change(proposal(TRIP), candidates, suggested, recorded_at=NOW)
    assert ambiguous.deferred.reason == "change_target_ambiguous"
    resolved = propose_change(proposal(TRIP, target="second"), candidates, ComparisonResult(), recorded_at=NOW)
    assert resolved.change_set.changes[0].target_memory_id == "second"


@pytest.mark.parametrize(("old_condition", "new_condition"), [(None, "经费批准"), ("经费批准", None)])
def test_compatibility_does_not_resolve_an_unspecified_condition(old_condition, new_condition):
    existing = TRIP.model_copy(update={"condition": old_condition})
    incoming = proposal(TRIP.model_copy(update={"condition": new_condition}), intent=None)
    comparison = ComparisonResult(relation="compatible", target_memory_id="wuhan")
    decision = propose_change(incoming, (view("wuhan", existing),), comparison, recorded_at=NOW)
    assert decision.deferred.reason == "condition_scope_unresolved"
    assert decision.deferred.proposal == incoming


def test_compatible_cross_project_reference_is_not_a_revision_target():
    old = MemoryContent(subject="潮汐", relation="使用", object="Rust", context=(("project", "潮汐"),))
    new = old.model_copy(update={"subject": "灯塔", "context": (("project", "灯塔"),)})
    incoming = proposal(new, text="灯塔项目使用Rust。", intent=None)
    candidates = (view("tide", old),)
    comparison = ComparisonResult(relation="compatible", target_memory_id="tide", same_identity=True)
    result = propose_change(incoming, candidates, comparison, recorded_at=NOW)
    addition, = result.change_set.changes
    assert addition.kind == "add" and addition.target_memory_id is None
    assert addition.proposal == incoming

    # The same reference cannot authorize merging across project boundaries.
    merge = propose_change(incoming, candidates, comparison.model_copy(update={"relation": "equivalent"}),
                           recorded_at=NOW)
    assert merge.deferred.reason == "target_scope_mismatch"
    truncated = propose_change(incoming, candidates, comparison, recorded_at=NOW, complete=False)
    assert truncated.deferred.reason == "new_identity_candidate_scope_truncated"

    foreign = propose_change(incoming, candidates, comparison.model_copy(update={"target_memory_id": "foreign"}),
                             recorded_at=NOW)
    assert foreign.deferred.reason == "target_outside_candidates"
