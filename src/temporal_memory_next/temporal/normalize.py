"""One conversion boundary from proposed time expressions to typed time values."""

from __future__ import annotations

from datetime import date, datetime
import re

from .models import QueryTimeNormalization, TargetTime, TimeAnnotation, TimeClaim
from .parse import parse_time


def _day(value: str, reference_at: datetime) -> date:
    """Only the supported exact day forms; month/year are never expanded."""
    chinese = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", value.strip())
    if chinese:
        return date(*(int(part) for part in chinese.groups()))
    parsed = parse_time(value, reference_at=reference_at)
    if parsed.valid_from is None or parsed.valid_from != parsed.valid_to:
        raise ValueError("unsupported_day_expression")
    return parsed.valid_from


def _instant(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("time_instant_requires_timezone")
    return result


def normalize_time(claims: tuple[TimeClaim, ...], *, source_text: str,
                   reference_at: datetime) -> TimeAnnotation:
    """Validate role/precision and bind each time value to its quoted basis."""
    fields, unsupported = {}, False
    seen = set()
    for claim in claims:
        if claim.role in seen:
            raise ValueError("duplicate_time_role")
        seen.add(claim.role)
        if claim.basis not in source_text:
            raise ValueError("time_basis_not_in_source")
        if claim.precision in {"month", "unknown"}:
            unsupported = True
            continue
        if claim.precision == "instant":
            if claim.role != "observed":
                raise ValueError("valid_boundary_requires_day_precision")
            value = _instant(claim.value)
            if value != _instant(claim.basis):
                raise ValueError("time_value_basis_mismatch")
            fields["observed_at"] = value
        else:
            try:
                basis = _day(claim.basis, reference_at)
            except ValueError:
                unsupported = True
                continue
            value = _day(claim.value, reference_at)
            if value != basis:
                raise ValueError("time_value_basis_mismatch")
            fields["observed_on" if claim.role == "observed" else claim.role] = value
    return TimeAnnotation(**fields, claims=claims, uncertainty="unknown_boundary" if unsupported else "none",
                          expression="；".join(claim.basis for claim in claims) or None)


def normalize_target_time(*, expression: str, earliest: str | None,
                          latest: str | None, source_text: str,
                          reference_at: datetime) -> TargetTime:
    """Preserve target wording; optional exact bounds must occur in that wording."""
    if not expression or expression not in source_text:
        raise ValueError("target_time_expression_not_in_source")
    dates = {_day(match.group(), reference_at) for match in re.finditer(
        r"\d{4}-\d{2}-\d{2}|\d{4}年\d{1,2}月\d{1,2}日|今天|今日|昨天|昨日", expression)}
    bounds = {}
    for name, raw in (("earliest", earliest), ("latest", latest)):
        if raw is not None:
            value = _day(raw, reference_at)
            if value not in dates:
                raise ValueError("target_time_boundary_without_basis")
            bounds[name] = value
    return TargetTime(expression=expression, **bounds)


def normalize_query_time(*, mode: str, valid_on: str | None,
                         known_as_of: str | None, reference_at: datetime) -> QueryTimeNormalization:
    """Return typed constraints or explicit clarification needs, never a fallback scope."""
    day, cutoff, gaps = None, None, []
    if valid_on is not None:
        try:
            day = _day(valid_on, reference_at)
        except ValueError:
            gaps.append("valid_on_requires_exact_day")
        if mode != "strict_history":
            gaps.append("valid_on_requires_strict_history")
    elif mode == "strict_history":
        gaps.append("strict_history_requires_valid_on")
    if known_as_of is not None:
        try:
            cutoff = _instant(known_as_of)
        except ValueError:
            gaps.append("known_as_of_requires_aware_instant")
    return QueryTimeNormalization(valid_on=day, known_as_of=cutoff,
                                  clarification_gaps=tuple(gaps))
