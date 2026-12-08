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


def select_views(snapshot: MemorySnapshot, scope: QueryTimeScope, *, include_history=False) -> tuple[MemoryView, ...]:
    sources = {source.source_id: source for source in snapshot.sources}
    histories = defaultdict(list)
    for version in snapshot.versions:
        histories[version.memory_id].append(version)
    selected = []
    for memory_id, versions in sorted(histories.items()):
        segments: list[MemoryView] = []
        segment_by_version = {}
        for version in sorted(versions, key=lambda item: item.revision):
            # Revisions depend on predecessors and their cumulative provenance.
            if not version.source_ids or not all(
                sid in sources and knowledge_visible(sources[sid].known_at, scope.known_as_of)
                for sid in version.source_ids
            ):
                break
            starts_segment = version.kind in ("add", "state_change")
            # Old stores revised the most recent segment. New versions can
            # explicitly address an earlier segment without reordering it.
            index = (segment_by_version[version.target_version_id] if version.target_version_id
                     else len(segments) - 1)
            previous = segments[index] if segments else None
            status = "withdrawn" if version.kind == "withdraw" else "active"
            if version.kind == "merge" and previous:
                status = previous.status  # new provenance does not undo withdrawal
            lineage = () if starts_segment or previous is None else previous.version_ids
            view = MemoryView(
                memory_id=memory_id, content=version.content, status=status,
                source_ids=version.source_ids, version_ids=(*lineage, version.version_id),
                direct_support=_direct_support(version, previous),
                current_version_id=version.version_id, recorded_at=version.recorded_at,
            )
            if starts_segment:
                segments.append(view)
                segment_by_version[version.version_id] = len(segments) - 1
            else:
                segments[index] = view
                segment_by_version[version.version_id] = index
        if scope.mode == "latest_known" and not include_history:
            selected.extend(segments[-1:] if segments and segments[-1].status == "active" else ())
        else:
            # State changes retain earlier assertions without inventing end dates.
            # Corrections replace their segment; withdrawals remove that segment.
            for index, segment in enumerate(segments):
                if segment.status == "active":
                    selected.append(segment.model_copy(update={
                        "status": "superseded" if index < len(segments) - 1 else "active",
                    }))
    return tuple(selected)
