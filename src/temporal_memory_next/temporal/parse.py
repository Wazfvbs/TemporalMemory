"""Small deterministic time parser; model adapters may propose expressions."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import re

from .models import TimeAnnotation


_DAY_OFFSETS = {
    "大前天": -3, "前天": -2, "前日": -2, "昨天": -1, "昨日": -1,
    "今天": 0, "今日": 0, "明天": 1, "明日": 1,
    "后天": 2, "后日": 2, "大后天": 3,
}
_WEEK_OFFSETS = {"上周": -1, "本周": 0, "这周": 0, "下周": 1}
_WEEKDAY = r"(?:(上周|本周|这周|下周)(?:周|星期|礼拜)?|周|星期|礼拜)([一二三四五六日天])"
_NUMERIC_DAY = r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{4}/\d{1,2}/\d{1,2})"
_ISO_DAY = r"(?:\d{8}|\d{4}-W\d{2}-[1-7]|\d{4}W\d{2}[1-7])"
_CHINESE_DAY = r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]"
# Keep date recognition in quoted ranges and targets aligned with the parser.
DAY_PATTERN = (rf"(?:{_WEEKDAY}|(?<!\d)(?:{_NUMERIC_DAY}|{_ISO_DAY})(?!\d)|(?<!\d){_CHINESE_DAY}"
               rf"|{'|'.join(_DAY_OFFSETS)}|元旦)")


def _resolve_day(value: str, anchor: date) -> date | None:
    if value in _DAY_OFFSETS:
        return anchor + timedelta(days=_DAY_OFFSETS[value])
    if value == "元旦":
        return date(anchor.year, 1, 1)
    if match := re.fullmatch(_WEEKDAY, value):
        week, name = match.groups()
        weekday = "一二三四五六日".index(name.replace("天", "日"))
        if week is None and weekday != anchor.weekday():
            return None
        return anchor + timedelta(days=7 * _WEEK_OFFSETS.get(week, 0) + weekday - anchor.weekday())
    if match := re.fullmatch(_CHINESE_DAY, value):
        year, month, day = match.groups()
        return date(int(year) if year else anchor.year, int(month), int(day))
    if re.fullmatch(_NUMERIC_DAY, value):
        year, month, day = re.split(r"[-/]", value)
        return date(int(year), int(month), int(day))
    # Retain previously supported compact ISO dates and ISO week dates with an explicit day.
    if re.fullmatch(_ISO_DAY, value):
        return date.fromisoformat(value)
    return None


def parse_time(expression: str | None, *, reference_at: datetime) -> TimeAnnotation:
    if not expression:
        return TimeAnnotation()
    value = expression.strip()
    if not value:
        return TimeAnnotation()
    if reference_at.tzinfo is None:
        raise ValueError("reference_at_must_be_timezone_aware")
    try:
        day = _resolve_day(value, reference_at.date())
    except (ValueError, OverflowError):
        day = None
    if day is None:
        return TimeAnnotation(expression=expression, uncertainty="unknown_boundary")
    return TimeAnnotation(valid_from=day, valid_to=day, expression=expression)
