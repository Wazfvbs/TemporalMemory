"""Small deterministic time parser; model adapters may propose expressions."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from .models import TimeAnnotation


def parse_time(expression: str | None, *, reference_at: datetime) -> TimeAnnotation:
    if not expression:
        return TimeAnnotation()
    value = expression.strip()
    if not value:
        return TimeAnnotation()
    if reference_at.tzinfo is None:
        raise ValueError("reference_at_must_be_timezone_aware")
    if value in {"今天", "今日"}:
        day = reference_at.date()
        return TimeAnnotation(valid_from=day, valid_to=day, expression=expression)
    if value in {"昨天", "昨日"}:
        day = reference_at.date() - timedelta(days=1)
        return TimeAnnotation(valid_from=day, valid_to=day, expression=expression)
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return TimeAnnotation(expression=expression, uncertainty="unknown_boundary")
    return TimeAnnotation(valid_from=day, valid_to=day, expression=expression)
