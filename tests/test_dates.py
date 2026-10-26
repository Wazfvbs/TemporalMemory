from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from temporal_memory.contracts import ValidDateRange
from temporal_memory.temporal import DateResolution, resolve_date_expression


RECORDED = datetime(2026, 1, 1, 9, 0, tzinfo=timezone(timedelta(hours=8)))


def test_explicit_chinese_and_iso_dates() -> None:
    for expression in ("2026-10-13", "2026年10月13日", "2026年10月13号"):
        result = resolve_date_expression(expression)
        assert result is not None
        assert result.earliest == result.latest == date(2026, 10, 13)
        assert result.original_text == expression


@pytest.mark.parametrize("expression", ["从2026年9月1日起", "自2026-09-01开始", "到2026年9月1日为止", "从2026年9月1号起"])
def test_date_frames_preserve_original_without_losing_exact_date(expression):
    result = resolve_date_expression(expression)
    assert result is not None
    assert result.earliest == result.latest == date(2026, 9, 1)
    assert result.original_text == expression


@pytest.mark.parametrize("expression", ["2026-02-30", "2026年13月1日", "明年春天", "2026/10/13"])
def test_invalid_or_unsupported_date_is_not_guessed(expression: str) -> None:
    assert resolve_date_expression(expression) is None


def test_relative_day_uses_record_time_and_keeps_original() -> None:
    result = resolve_date_expression("昨天", recorded_at=RECORDED)
    assert result is not None
    assert result.earliest == result.latest == date(2025, 12, 31)
    assert result.reference_recorded_at == RECORDED
    assert result.original_text == "昨天"


def test_relative_day_requires_aware_reference() -> None:
    assert resolve_date_expression("昨天") is None
    assert resolve_date_expression("昨天", recorded_at=datetime(2026, 1, 1)) is None


def test_date_resolution_rejects_naive_reference() -> None:
    with pytest.raises(ValidationError):
        DateResolution(
            original_text="今天",
            earliest=date(2026, 1, 1),
            latest=date(2026, 1, 1),
            granularity="day",
            reference_recorded_at=datetime(2026, 1, 1),
        )


def test_relative_date_overflow_is_not_guessed() -> None:
    near_max = datetime(9999, 12, 31, tzinfo=timezone.utc)
    assert resolve_date_expression("明天", recorded_at=near_max) is None


def test_prior_week_onset_remains_a_range() -> None:
    result = resolve_date_expression("上周开始", recorded_at=RECORDED)
    assert result is not None
    assert result.earliest == date(2025, 12, 22)
    assert result.latest == date(2025, 12, 28)
    assert result.granularity == "week"


def test_date_range_end_is_inclusive_and_ordered() -> None:
    interval = ValidDateRange(valid_from=date(2026, 10, 1), valid_to=date(2026, 10, 3))
    assert interval.contains(date(2026, 10, 3)) is True
    assert interval.contains(date(2026, 10, 4)) is False
    with pytest.raises(ValidationError):
        ValidDateRange(valid_from=date(2026, 10, 4), valid_to=date(2026, 10, 3))


def test_unknown_end_does_not_prove_continued_validity() -> None:
    interval = ValidDateRange(valid_from=date(2026, 10, 1))
    assert interval.contains(date(2026, 9, 30)) is False
    assert interval.contains(date(2026, 10, 3)) is None


def test_overlap_uses_inclusive_bounds_and_preserves_uncertainty() -> None:
    first = ValidDateRange(valid_from=date(2026, 10, 1), valid_to=date(2026, 10, 3))
    touching = ValidDateRange(valid_from=date(2026, 10, 3), valid_to=date(2026, 10, 5))
    later = ValidDateRange(valid_from=date(2026, 10, 4), valid_to=date(2026, 10, 6))
    unknown_end = ValidDateRange(valid_from=date(2026, 10, 3))
    assert first.overlaps(touching) is True
    assert first.overlaps(later) is False
    assert first.overlaps(unknown_end) is None
