"""Small, deterministic date resolution for Phase 1.

Resolution describes the *possible date of a mention*. In particular, a
week-long mention is not silently converted to its first day as fact validity.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator


class DateResolution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    original_text: str
    earliest: date
    latest: date
    granularity: Literal["day", "week"]
    reference_recorded_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def valid_bounds(self) -> DateResolution:
        if self.earliest > self.latest:
            raise ValueError("earliest must be on or before latest")
        return self


_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_ZH_DATE = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})(?:日|号)$")
_DAY_OFFSETS = {"前天": -2, "昨天": -1, "今天": 0, "当天": 0, "明天": 1, "后天": 2}
_RELATIVE_DAYS = re.compile(r"^(\d{1,3})天(前|后)$")
_FRAMED_DATE = re.compile(
    r"^(?:从|自|到|至)?(?P<date>\d{4}年\d{1,2}月\d{1,2}(?:日|号)|\d{4}-\d{1,2}-\d{1,2}|前天|昨天|今天|当天|明天|后天|上周)"
    r"(?:起|开始|为止|止)?$"
)


def resolve_date_expression(
    expression: str, *, recorded_at: datetime | None = None
) -> DateResolution | None:
    """Resolve a supported short Chinese expression without guessing.

    Return None for unsupported expressions. A relative expression requires an
    aware recorded_at; absolute dates do not. The source text is preserved.
    """

    text = expression.strip()
    framed = _FRAMED_DATE.fullmatch(text)
    if framed:
        text = framed.group("date")
    match = _ISO_DATE.fullmatch(text) or _ZH_DATE.fullmatch(text)
    if match:
        try:
            day = date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
        return DateResolution(
            original_text=expression, earliest=day, latest=day, granularity="day"
        )

    if recorded_at is None or recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
        return None
    reference_day = recorded_at.date()

    if text in _DAY_OFFSETS:
        try:
            day = reference_day + timedelta(days=_DAY_OFFSETS[text])
        except OverflowError:
            return None
        return DateResolution(
            original_text=expression,
            earliest=day,
            latest=day,
            granularity="day",
            reference_recorded_at=recorded_at,
        )

    relative_days = _RELATIVE_DAYS.fullmatch(text)
    if relative_days:
        offset = int(relative_days.group(1))
        if relative_days.group(2) == "前":
            offset = -offset
        try:
            day = reference_day + timedelta(days=offset)
        except OverflowError:
            return None
        return DateResolution(
            original_text=expression,
            earliest=day,
            latest=day,
            granularity="day",
            reference_recorded_at=recorded_at,
        )

    if text in {"上周", "上周开始"}:
        # "上周开始" locates an onset somewhere in the prior calendar week;
        # it does not identify Monday as the actual onset date.
        monday_this_week = reference_day - timedelta(days=reference_day.weekday())
        try:
            earliest = monday_this_week - timedelta(days=7)
        except OverflowError:
            return None
        return DateResolution(
            original_text=expression,
            earliest=earliest,
            latest=earliest + timedelta(days=6),
            granularity="week",
            reference_recorded_at=recorded_at,
        )

    return None
