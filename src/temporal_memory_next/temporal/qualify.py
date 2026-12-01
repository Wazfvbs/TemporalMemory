"""Pure time rules: no database, memory model or application dependencies."""

from datetime import datetime

from .models import QueryTimeScope, TimeAnnotation, TimeQualification


def knowledge_visible(known_at: datetime, cutoff: datetime | None) -> bool:
    """Source knowledge time, never database import wall time."""
    return cutoff is None or known_at <= cutoff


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
    if scope.mode == "latest_known" and len(times) > 1:
        definite = tuple(time for time in times if time.uncertainty != "uncertain_interval")
        starts = [time.valid_from for time in definite if time.valid_from is not None]
        ends = [time.valid_to for time in definite if time.valid_to is not None]
        if starts and ends and max(starts) > min(ends):
            return TimeQualification(status="not_applicable", reason="path_intervals_disjoint")
        if not all(time.valid_from is not None and time.valid_to is not None
                   and time.uncertainty != "uncertain_interval" for time in times):
            return TimeQualification(status="unknown", reason="path_coexistence_not_proven")
    return TimeQualification(status="supported", reason="all_path_facts_qualified")
