"""Identity boundaries that must survive extraction using an open context."""
from datetime import date, datetime, timezone

import pytest

from temporal_memory_next.memory.identity import equivalent, matches_context, same_scope
from temporal_memory_next.memory.models import MemoryContent
from temporal_memory_next.temporal.models import TimeAnnotation, TimeClaim
from temporal_memory_next.temporal.normalize import normalize_time


def content(**fields):
    return MemoryContent(subject="我", relation="使用", object="Rust", **fields)


def test_conflicting_qualifiers_do_not_become_a_single_purpose_match():
    first = content(context=(("用途", "采集"), ("usage", "部署")))
    second = content(context=(("purpose", "部署"),))
    assert not equivalent(first, second)
    assert not matches_context(second.context, first.context)
    assert matches_context((), first.context)


@pytest.mark.parametrize("context", [
    (("project", "星河-01项目"), ("用途", "部署")),
    (("project", "星河-01"), ("用途", "采集")),
    (("project", "星河-01"), ("role", "部署")),
])
def test_purpose_key_equivalence_does_not_imply_entity_role_or_value_equivalence(context):
    actual = content(context=(("project", "星河-01"), ("usage", "部署")))
    other = content(context=context)
    assert not same_scope(actual, other)
    assert not matches_context(other.context, actual.context)


def test_unresolved_month_claims_are_not_the_same_withdrawal_target():
    def from_month(label):
        claim = TimeClaim(role="valid_from", precision="month", value=label, basis=label)
        return normalize_time((claim,), source_text=label, reference_at=datetime(2026, 11, 25, tzinfo=timezone.utc))

    first, second = from_month("2026年3月"), from_month("2026年8月")
    assert first.valid_from is second.valid_from is None
    assert not equivalent(content(time=first), content(time=second))
    # Read older records that predate structured time claims.
    assert not equivalent(content(time=TimeAnnotation(uncertainty="unknown_boundary", expression="三月上旬")),
                          content(time=TimeAnnotation(uncertainty="unknown_boundary", expression="六月上旬")))


def test_repeat_observation_and_alternative_wording_of_exact_bounds_keep_identity():
    boundary = date(2026, 4, 1)
    a = TimeAnnotation(valid_from=boundary, observed_on=boundary, expression="2026-04-01")
    b = TimeAnnotation(valid_from=boundary, observed_on=date(2026, 7, 1), expression="2026年4月1日")
    assert equivalent(content(time=a), content(time=b))
