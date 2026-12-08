"""One conversion boundary from proposed time expressions to typed time values."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import re

from .models import QueryTimeNormalization, TargetTime, TimeAnnotation, TimeClaim
from .parse import DAY_PATTERN, parse_time


def _day(value: str, reference_at: datetime) -> date:
    """Only the supported exact day forms; month/year are never expanded."""
    parsed = parse_time(value, reference_at=reference_at)
    if parsed.valid_from is None or parsed.valid_from != parsed.valid_to:
        raise ValueError("unsupported_day_expression")
    return parsed.valid_from


def _mentioned_days(text: str, reference_at: datetime, *, within: str | None = None) -> set[date]:
    # Treat an approximator and its day as one mention so a different, exact
    # endpoint in the same expression can still ground a bound.
    prefix = r"(?P<approx_prefix>(?:大约|大概|大致|约莫|差不多|约)(?:在|是|为)?\s*)?"
    suffix = r"(?P<approx_suffix>\s*(?:前后|左右|上下|附近))?"
    spans = [m.span() for m in re.finditer(re.escape(within), text)] if within is not None else None
    days = set()
    for match in re.finditer(prefix + DAY_PATTERN + suffix, text):
        if match["approx_prefix"] or match["approx_suffix"]:
            continue
        if spans is not None and not any(start <= match.start() and match.end() <= end for start, end in spans):
            continue
        day = parse_time(match.group(), reference_at=reference_at).valid_from
        if day is not None:
            days.add(day)
    return days


def _instant(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("time_instant_requires_timezone")
    return result


def _observed_instant(value: str) -> datetime | None:
    try:
        return _instant(value)
    except ValueError as exc:
        if str(exc) == "time_instant_requires_timezone":
            raise
        return None


def normalize_condition_period(expression: str | None, reference_at: datetime) -> str | None:
    """Anchor explicit relative periods in a premise; recurring periods keep their wording."""
    weeks = {"上周": -1, "本周": 0, "这周": 0, "下周": 1,
             "上周末": -1, "本周末": 0, "这周末": 0, "下周末": 1}
    if expression in weeks:
        monday = reference_at.date() + timedelta(days=7 * weeks[expression] - reference_at.weekday())
        start = monday + timedelta(days=5) if expression.endswith("末") else monday
        return f"{start.isoformat()}/{(monday + timedelta(days=6)).isoformat()}"
    if expression in {"今天", "今日", "昨天", "昨日"}:
        return _day(expression, reference_at).isoformat()
    return expression


def _grounded_boundary(claim: TimeClaim, text: str, assertion_terms: tuple[str, ...]) -> bool:
    # The date substring identifies a day. Text immediately adjacent to that
    # occurrence must assign its role, e.g. an endpoint of an explicit range.
    statements = [part.strip() for part in re.split(r"[。！？；;!?\n]|\.(?=\s|$)", text) if part.strip()]
    if len(statements) > 1:
        # A date in a different statement cannot ground this assertion. When
        # normalized terms do not occur literally, S can supply a tighter quote.
        matches = [part for part in statements if claim.basis in part
                   and assertion_terms and all(term in part for term in assertion_terms)]
        if len(matches) != 1:
            return False
        text = matches[0]
    span = claim.role_basis or text
    if text.count(claim.basis) != 1 or (claim.role_basis and text.count(claim.role_basis) != 1):
        return False
    if span.count(claim.basis) != 1:
        return False
    before, _, after = span.partition(claim.basis)
    before, after = before.rstrip(), after.lstrip()
    delimiter = r"(?:至|到|~|～|—|–|to\b)"
    if claim.role == "valid_from":
        return bool(re.search(r"(?:自从|始于|开始于|起始日[是为：:]?|\bfrom|\bsince)$", before, re.I)
                    or re.match(r"(?:起|开始|生效)", after)
                    or re.match(delimiter + r"\s*" + DAY_PATTERN, after, re.I))
    return bool(re.search(DAY_PATTERN + r"\s*" + delimiter + "$", before, re.I)
                or re.search(r"(?:有效至|有效到|持续至|持续到|结束于|\buntil|\bthrough)$", before, re.I)
                or re.match(r"(?:为止|截止|结束|到期)", after))


def normalize_time(claims: tuple[TimeClaim, ...], *, source_text: str,
                   reference_at: datetime, assertion_terms: tuple[str, ...] = ()) -> TimeAnnotation:
    """Validate role/precision and bind each time value to its quoted basis."""
    fields, unsupported = {}, False
    warnings = []
    seen = set()
    for claim in claims:
        if claim.role in seen:
            raise ValueError("duplicate_time_role")
        seen.add(claim.role)
        if claim.basis not in source_text:
            if (claim.role == "valid_from" and claim.precision == "day"
                    and claim.value in {reference_at.date().isoformat(), "今天", "今日"}):
                warnings.append("valid_from_message_clock_without_source")
                unsupported = True
                continue
            raise ValueError("time_basis_not_in_source")
        if claim.role == "observed" and claim.role_basis is not None and (
                claim.role_basis not in source_text or claim.basis not in claim.role_basis):
            warnings.append("observed_role_basis_detached")
            unsupported = True
            continue
        if claim.precision in {"month", "unknown"}:
            unsupported = True
            continue
        if claim.precision == "instant":
            if claim.role != "observed":
                raise ValueError("valid_boundary_requires_day_precision")
            value = _observed_instant(claim.value)
            basis = _observed_instant(claim.basis)
            if value is None or basis is None:
                warnings.append("observed_value_unparsed")
                unsupported = True
                continue
            if value != basis:
                raise ValueError("time_value_basis_mismatch")
            fields["observed_at"] = value
        else:
            try:
                basis = _day(claim.basis, reference_at)
            except ValueError:
                unsupported = True
                continue
            try:
                value = _day(claim.value, reference_at)
            except ValueError:
                if claim.role != "observed":
                    raise
                warnings.append("observed_value_unparsed")
                unsupported = True
                continue
            if value != basis:
                raise ValueError("time_value_basis_mismatch")
            if claim.role != "observed" and not _grounded_boundary(claim, source_text, assertion_terms):
                warnings.append(f"{claim.role}_without_role_evidence")
                unsupported = True
                continue
            fields["observed_on" if claim.role == "observed" else claim.role] = value
    return TimeAnnotation(**fields, claims=claims, uncertainty="unknown_boundary" if unsupported else "none",
                          warnings=tuple(warnings),
                          expression="；".join(claim.basis for claim in claims) or None)


def normalize_target_time(*, expression: str, earliest: str | None,
                          latest: str | None, source_text: str,
                          reference_at: datetime) -> TargetTime:
    """Preserve target wording; optional exact bounds must occur in that wording."""
    if not expression or expression not in source_text:
        raise ValueError("target_time_expression_not_in_source")
    dates = _mentioned_days(source_text, reference_at, within=expression)
    bounds = {}
    for name, raw in (("earliest", earliest), ("latest", latest)):
        if raw is not None:
            value = _day(raw, reference_at)
            if value not in dates:
                raise ValueError("target_time_boundary_without_basis")
            bounds[name] = value
    return TargetTime(expression=expression, **bounds)


def association_time_request(mode: str, valid_on: str | None, *, question: str,
                             association: bool, reference_at: datetime) -> tuple[str, str | None]:
    """An explicit coincidence requirement cannot be answered as a looser association."""
    if not association:
        return mode, valid_on
    cues = re.finditer(r"同一天|同一日|同日|同一时刻|当时同时|on the same day|at the same time", question, re.I)
    optional = r"(?:不必|无需|无须|不用|不要求|不需要|不限于|不一定要|不一定|need not|do not have to)(?:成立|发生|是|在|为|be|occur|\s)*$"
    if not any(not re.search(optional, question[:cue.start()], re.I) for cue in cues):
        return mode, valid_on
    if valid_on:
        try:
            grounded = _day(valid_on, reference_at) in _mentioned_days(question, reference_at)
        except ValueError:
            grounded = False
        if not grounded:
            valid_on = None
    return "strict_history", valid_on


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
