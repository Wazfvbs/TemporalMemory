"""Browse the same adopted knowledge view used by query and graph."""

from datetime import datetime, timezone

from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.temporal.models import QueryTimeScope
from temporal_memory_next.temporal.qualify import knowledge_visible, qualify
from temporal_memory_next.graph.projection import project

from .contracts import BrowseRequest, BrowseResult, EvidenceQualification, GraphBrowseResult


class BrowseApplication:
    def __init__(self, *, store, memory: MemoryService | None = None):
        self.store = store
        self.memory = memory or MemoryService()

    def browse(self, request: BrowseRequest) -> BrowseResult:
        scope = QueryTimeScope(
            mode="strict_history" if request.valid_on else "latest_known",
            reference_at=datetime.now(timezone.utc),
            valid_on=request.valid_on, known_as_of=request.known_as_of,
        )
        records = self.memory.select_view(self.store.read_snapshot(request.session_id), scope)
        return BrowseResult(records=records, qualifications=tuple(
            EvidenceQualification(memory_id=record.memory_id, version_id=record.current_version_id,
                                  source_ids=record.supporting_source_ids,
                                  **qualify(record.content.time, scope).model_dump(exclude={"source_ids"}))
            for record in records
        ))

    def graph(self, request: BrowseRequest) -> GraphBrowseResult:
        view = self.browse(request)
        return GraphBrowseResult(graph=project(view.records), qualifications=view.qualifications,
                                 known_as_of=request.known_as_of, valid_on=request.valid_on)

    def source(self, session_id: str, source_id: str, *, known_as_of=None):
        snapshot = self.store.read_snapshot(session_id)
        record = next((source for source in snapshot.sources if source.source_id == source_id
                       and knowledge_visible(source.known_at, known_as_of)), None)
        if record is None:
            raise KeyError(source_id)
        return record

    def versions(self, session_id: str, memory_id: str, *, known_as_of=None):
        snapshot = self.store.read_snapshot(session_id)
        sources = {source.source_id for source in snapshot.sources
                   if knowledge_visible(source.known_at, known_as_of)}
        versions = []
        for version in sorted((v for v in snapshot.versions if v.memory_id == memory_id),
                              key=lambda version: version.revision):
            if not version.source_ids or not set(version.source_ids) <= sources:
                break
            versions.append(version)
        if not versions:
            raise KeyError(memory_id)
        return tuple(sorted(versions, key=lambda version: version.revision))
