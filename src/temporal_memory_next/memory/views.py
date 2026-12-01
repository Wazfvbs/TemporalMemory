"""Reconstruct adopted assertions before retrieval; validity is owned by T."""

from collections import defaultdict

from temporal_memory_next.temporal.models import QueryTimeScope
from temporal_memory_next.temporal.qualify import knowledge_visible

from .models import MemorySnapshot, MemoryVersion, MemoryView, SourceSupport


def _direct_support(version: MemoryVersion, previous: MemoryView | None) -> tuple[SourceSupport, ...]:
    """Replace support on a change of value; accumulate only on confirmation."""
    if version.kind == "withdraw":
        return ()
    support = {}
    if previous is not None and version.kind == "merge":
        support.update(((entry.source_id, entry.observation), entry) for entry in previous.direct_support or ())
    quote = version.source_quote
    observation = version.source_observation
    if quote is not None:
        source_id = quote.source_id
    else:
        # In older stores the newly added ID is knowable, but its text span
        # was never saved. A source reused by a correction may leave no delta.
        prior = set(previous.source_ids) if previous else set()
        added = [sid for sid in version.source_ids if sid not in prior]
        if len(added) == 1:
            source_id = added[0]
        elif len(version.source_ids) == 1:
            source_id = version.source_ids[0]
        else:
            return tuple(support.values())
        # Older merge rows copied the adopted content, so its observation
        # cannot be attributed to the message that triggered that merge.
        if version.kind != "merge":
            observation = version.content.time.observed_at or version.content.time.observed_on
    support.setdefault((source_id, observation), SourceSupport(source_id=source_id, quote=quote, observation=observation))
    return tuple(support.values())


def _visible_history(snapshot: MemorySnapshot, known_as_of):
    """Yield segment, causal predecessor and visible version in audit order."""
    sources = {s.source_id for s in snapshot.sources if knowledge_visible(s.known_at, known_as_of)}
    histories = defaultdict(list)
    for version in snapshot.versions:
        histories[version.memory_id].append(version)
    for memory_id in sorted(histories):
        current_segment = None
        segment_by_version, heads, visible = {}, {}, set()
        for version in sorted(histories[memory_id], key=lambda item: item.revision):
            target = version.revises_version_id
            segment = segment_by_version[target] if target is not None else current_segment
            parent = heads.get(segment)
            if target is not None and target != parent:
                raise ValueError("historical_target_is_not_segment_head")
            if version.kind in ("add", "state_change"):
                current_segment = segment = version.version_id
            segment_by_version[version.version_id] = segment
            heads[segment] = version.version_id

            # Revisions can be imported out of knowledge order. A hidden step
            # blocks its dependants, while another segment may still be visible.
            if not version.source_ids or not sources.issuperset(version.source_ids):
                continue
            if parent is not None and parent not in visible:
                continue
            visible.add(version.version_id)
            yield segment, parent, version


def visible_versions(snapshot: MemorySnapshot, memory_id: str, known_as_of=None) -> tuple[MemoryVersion, ...]:
    result = []
    seen = set()
    for _, _, version in _visible_history(snapshot, known_as_of):
        if version.memory_id != memory_id:
            continue
        if version.previous_version_id is not None and version.previous_version_id not in seen:
            # The chronological predecessor belongs to a separately hidden branch.
            version = version.model_copy(update={"previous_version_id": None})
        result.append(version)
        seen.add(version.version_id)
    return tuple(result)


def _adopted_views(snapshot: MemorySnapshot, scope: QueryTimeScope, *, latest_only: bool):
    view_by_version = {}
    memories = defaultdict(dict)
    for segment, parent, version in _visible_history(snapshot, scope.known_as_of):
        previous = view_by_version.get(parent)
        status = "withdrawn" if version.kind == "withdraw" else "active"
        if version.kind == "merge" and previous:
            status = previous.status
        lineage = () if segment == version.version_id or previous is None else previous.version_ids
        view = MemoryView(
            memory_id=version.memory_id, content=version.content, status=status,
            source_ids=version.source_ids, version_ids=(*lineage, version.version_id),
            direct_support=_direct_support(version, previous),
            current_version_id=version.version_id, recorded_at=version.recorded_at,
        )
        memories[version.memory_id][segment] = view
        view_by_version[version.version_id] = view

    selected = []
    for segments in memories.values():
        latest = next(reversed(segments))
        for segment, view in segments.items():
            if view.status == "withdrawn":
                continue
            if segment == latest:
                selected.append(view)
            elif not latest_only:
                selected.append(view.model_copy(update={"status": "superseded"}))
    return tuple(selected)


def revision_candidates(snapshot: MemorySnapshot, scope: QueryTimeScope) -> tuple[MemoryView, ...]:
    """The adopted head of each visible segment, including superseded states."""
    return _adopted_views(snapshot, scope, latest_only=False)


def select_views(snapshot: MemorySnapshot, scope: QueryTimeScope) -> tuple[MemoryView, ...]:
    return _adopted_views(snapshot, scope, latest_only=scope.mode == "latest_known")
