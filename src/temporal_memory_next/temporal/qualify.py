"""Pure time rules: no database, memory model or application dependencies."""

from datetime import date, datetime

from .models import QueryTimeScope, TimeAnnotation, TimeQualification


def knowledge_visible(known_at: datetime, cutoff: datetime | None) -> bool:
    """Source knowledge time, never database import wall time."""
    return cutoff is None or known_at <= cutoff


def observation_precedes(incoming: date | None, existing: date | None) -> bool:
    """Compare only recorded observations. Day precision cannot order two events on one day."""
    if incoming is None or existing is None:
        return False
    if (isinstance(incoming, datetime) and incoming.utcoffset() is not None
            and isinstance(existing, datetime) and existing.utcoffset() is not None):
        return incoming < existing
    a = incoming.date() if isinstance(incoming, datetime) else incoming
    b = existing.date() if isinstance(existing, datetime) else existing
    return a < b


def qualify(time: TimeAnnotation, scope: QueryTimeScope) -> TimeQualification:
    if scope.mode == "latest_known":
        return TimeQualification(status="supported", reason="latest_known_assertion")
    day = scope.valid_on
    assert day is not None
    if time.uncertainty == "uncertain_interval":
        return TimeQualification(status="unknown", reason="possible_interval_not_confirmed")
    start, end = time.valid_from, time.valid_to
    if start is not None and day < start:
        return TimeQualification(status="not_applicable", reason="valid_interval_not_started")
    if end is not None and day > end:
        return TimeQualification(status="not_applicable", reason="valid_interval_ended")
    if (start is not None and end is not None) or day in (start, end):
        return TimeQualification(status="supported", reason="explicit_valid_time_covers_day")
    return TimeQualification(status="unknown", reason="valid_start_unknown" if start is None else "valid_end_unknown")


def qualify_path(times: tuple[TimeAnnotation, ...], scope: QueryTimeScope) -> TimeQualification:
    if not times:
        return TimeQualification(status="unknown", reason="path_has_no_facts")
    results = tuple(qualify(time, scope) for time in times)
    # An impossible edge invalidates a path even if another edge is unknown.
    for status, reason in (("not_applicable", "path_contains_inapplicable_fact"),
                           ("unknown", "path_contains_unknown_time")):
        if any(result.status == status for result in results):
            return TimeQualification(status=status, reason=reason)
    reason = "known_association_only" if scope.mode == "latest_known" else "all_edges_cover_requested_day"
    return TimeQualification(status="supported", reason=reason)
