"""Decision-level checks for independent facts and addressed withdrawals."""

from datetime import date, datetime, timezone

import pytest

from temporal_memory_next.memory.changes import needs_comparison, propose_change
from temporal_memory_next.memory.models import (
    ComparisonResult, MemoryContent, MemoryProposal, MemoryView, SourceQuote, SourceSupport,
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


@pytest.mark.parametrize("intent", [None, "add"])
def test_compatible_cross_project_reference_is_not_a_revision_target(intent):
    old = MemoryContent(subject="潮汐", relation="使用", object="Rust", context=(("project", "潮汐"),))
    new = old.model_copy(update={"subject": "灯塔", "context": (("project", "灯塔"),)})
    incoming = proposal(new, text="灯塔项目使用Rust。", intent=intent)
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
    for reference in (comparison, comparison.model_copy(update={"target_version_id": "tide-v1"})):
        truncated = propose_change(incoming, candidates, reference, recorded_at=NOW, complete=False)
        change, = truncated.change_set.changes
        assert (change.kind, change.target_memory_id, change.reason) == ("add", None, "new_memory_bounded_scope")
        assert change.proposal == incoming

    foreign = propose_change(incoming, candidates, comparison.model_copy(update={"target_memory_id": "foreign"}),
                             recorded_at=NOW)
    assert foreign.deferred.reason == "target_outside_candidates"


@pytest.mark.parametrize(("relation", "reason"), [
    ("uncertain", "semantic_identity_uncertain"),
    ("contradictory", "conflict_without_explicit_revision"),
])
def test_truncated_ordinary_add_with_unresolved_comparison_defers(relation, reason):
    candidates = (view("suzhou", TRIP.model_copy(update={"object": "苏州"})),)
    result = propose_change(proposal(TRIP, intent="add"), candidates, ComparisonResult(relation=relation),
                            recorded_at=NOW, complete=False)
    assert result.deferred.reason == reason and result.change_set is None


def test_truncated_ordinary_duplicate_uses_the_existing_identity():
    candidates = (view("wuhan", TRIP),)
    result = propose_change(proposal(TRIP, intent=None), candidates, ComparisonResult(),
                            recorded_at=NOW, complete=False)
    change, = result.change_set.changes
    assert (change.kind, change.target_memory_id) == ("merge", "wuhan")


def test_truncated_project_alias_remains_pending():
    declaration = MemoryContent(subject="甲", relation="project_alias", object="乙", object_type="project")
    incoming = proposal(declaration, text="甲和乙是同一个项目。", intent=None)
    result = propose_change(incoming, (view("wuhan", TRIP),), ComparisonResult(), recorded_at=NOW, complete=False)
    assert result.deferred.reason == "new_identity_candidate_scope_truncated" and result.change_set is None


JAN = date(2026, 1, 1)
JUN = date(2026, 6, 1)
HOME = MemoryContent(subject="我", relation="居住地", object="杭州", time=TimeAnnotation(observed_on=JAN))


def residence_decision(incoming_time, *, previous=HOME, support=(), same_identity=True,
                       complete=True, peers=(), modality="fact", intent=None):
    old = view("home", previous).model_copy(update={"direct_support": support})
    incoming = proposal(HOME.model_copy(update={"object": "上海", "modality": modality, "time": incoming_time}),
                        text="我住上海。", intent=intent)
    comparison = ComparisonResult(relation="contradictory", same_identity=same_identity,
                                  target_memory_id=old.memory_id, target_version_id=old.current_version_id)
    return propose_change(incoming, (old, *peers), comparison, recorded_at=NOW, complete=complete)


@pytest.mark.parametrize("intent", [None, "add"])
@pytest.mark.parametrize(("previous", "incoming"), [
    (TimeAnnotation(observed_on=JAN), TimeAnnotation(observed_on=JUN)),
    (TimeAnnotation(observed_on=JAN), TimeAnnotation(valid_from=JUN)),
    (TimeAnnotation(valid_from=JAN), TimeAnnotation(observed_on=JUN)),
    (TimeAnnotation(valid_from=JAN), TimeAnnotation(valid_from=JUN)),
    (TimeAnnotation(observed_at=datetime(2026, 6, 1, 8, tzinfo=timezone.utc)),
     TimeAnnotation(observed_at=datetime(2026, 6, 1, 9, tzinfo=timezone.utc))),
])
def test_strict_fact_order_can_advance_a_unique_slot(intent, previous, incoming):
    support = (SourceSupport(source_id="earlier", observation=JAN), SourceSupport(source_id="undated"))
    result = residence_decision(incoming, previous=HOME.model_copy(update={"time": previous}),
                                support=support, intent=intent)
    change, = result.change_set.changes
    assert (change.kind, change.reason, change.target_memory_id) == (
        "state_change", "implicit_temporal_state_change", "home")


@pytest.mark.parametrize(("incoming", "options"), [
    (TimeAnnotation(), {}),
    (TimeAnnotation(observed_on=JUN), {"previous": HOME.model_copy(update={"time": TimeAnnotation()}),
                                      "support": (SourceSupport(source_id="dated", observation=JAN),)}),
    (TimeAnnotation(observed_on=JAN), {}),
    (TimeAnnotation(observed_on=date(2025, 12, 31)), {}),
    (TimeAnnotation(observed_on=JUN), {"complete": False}),
    (TimeAnnotation(observed_on=JUN), {"same_identity": False}),
    (TimeAnnotation(observed_on=JUN), {"modality": "preference"}),
    (TimeAnnotation(observed_on=JUN), {"modality": "plan", "previous": HOME.model_copy(update={"modality": "plan"})}),
    (TimeAnnotation(observed_on=JUN), {"peers": (view("other", HOME.model_copy(update={"object": "广州"})),)}),
    (TimeAnnotation(valid_from=JUN), {"support": (SourceSupport(source_id="same-day", observation=JUN),)}),
    (TimeAnnotation(observed_on=JUN), {"support": (SourceSupport(source_id="later", observation=date(2026, 6, 2)),)}),
    (TimeAnnotation(valid_from=JAN, observed_on=JUN), {}),
    (TimeAnnotation(observed_at=datetime(2026, 1, 1, 23, tzinfo=timezone.utc)), {}),
])
def test_implicit_revision_requires_unique_complete_identity_and_all_fact_times_strictly_earlier(incoming, options):
    decision = residence_decision(incoming, **options)
    assert decision.change_set is None and decision.deferred.reason == "conflict_without_explicit_revision"


@pytest.mark.parametrize("target_version_id", [None, "home-v1", "home-v2"])
def test_implicit_change_cannot_pick_from_competing_segments(target_version_id):
    old = view("home", HOME).model_copy(update={"status": "superseded"})
    current = old.model_copy(update={"current_version_id": "home-v2", "status": "active",
                                     "content": HOME.model_copy(update={"object": "广州"})})
    incoming = proposal(HOME.model_copy(update={"object": "上海", "time": TimeAnnotation(observed_on=JUN)}), intent=None)
    comparison = ComparisonResult(relation="contradictory", target_memory_id="home",
                                  target_version_id=target_version_id, same_identity=True)
    decision = propose_change(incoming, (old, current), comparison, recorded_at=NOW)
    assert decision.change_set is None and decision.deferred.reason == "conflict_without_explicit_revision"


def test_ordinary_conflict_with_different_scope_and_unconfirmed_identity_remains_deferred():
    old = view("home", HOME)
    incoming = proposal(HOME.model_copy(update={"subject": "同事", "object": "上海", "time": TimeAnnotation(observed_on=JUN)}),
                        intent=None)
    comparison = ComparisonResult(relation="contradictory", target_memory_id=old.memory_id, same_identity=False)
    decision = propose_change(incoming, (old,), comparison, recorded_at=NOW)
    assert decision.change_set is None and decision.deferred.reason == "conflict_without_explicit_revision"
