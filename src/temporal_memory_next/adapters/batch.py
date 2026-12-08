"""A UTF-8 source-file client of the public remember and browse use cases."""

from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, timezone
from typing import Literal

from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import SourceMessage
from .batch_contracts import BatchBrowseMetadata, BatchExportRequest, BatchFileLine, BatchImportReport, FORMAT


class SourceBatchClient:
    def __init__(self, *, write: WriteApplication, browse: BrowseApplication,
                 semantic_mode: Literal["mock", "unspecified"] = "unspecified"):
        self.write = write
        self.browse = browse
        self.semantic_mode = semantic_mode

    def import_lines(self, lines: Iterable[str | bytes], *, imported_at: datetime | None = None) -> dict:
        """Validate every row first, then submit in knowledge order, stable on ties."""
        imported_at = imported_at if imported_at is not None else datetime.now(timezone.utc)
        if imported_at.utcoffset() is None:
            raise ValueError("import_clock_requires_timezone")
        results = {}
        sources = []
        for number, line in enumerate(lines, start=1):
            try:
                text = line.decode("utf-8") if isinstance(line, bytes) else line
                entry = BatchFileLine.model_validate_json(text).root
                if isinstance(entry, BatchBrowseMetadata):
                    results[number] = {"status": "export_metadata"}
                    continue
                sources.append((number, entry))
            except ValueError as exc:
                results[number] = {"status": "invalid_input", "error": str(exc)}

        for number, source in sorted(sources, key=lambda item: item[1].known_at):
            result = {"source_id": source.source_id, "session_id": source.session_id,
                      "message_at": source.message_at, "known_at": source.known_at}
            try:
                result.update(self._submit(source))
            except StageFailure as exc:
                result.update(status="failed", error=exc.error, write=exc.result)
            except Exception as exc:
                result.update(status="failed", error={"code": type(exc).__name__, "message": str(exc)}, write=None)
            results[number] = result
        rows = tuple(dict(line=number, **item) for number, item in sorted(results.items()))
        return BatchImportReport(
            format=FORMAT, imported_at=imported_at, semantic_mode=self.semantic_mode, rows=rows,
            counts=dict(Counter(row["status"] for row in rows)),
            write_status_counts=dict(Counter(row["write"].status for row in rows if row.get("write"))),
        ).model_dump(mode="json")

    def _submit(self, source: SourceMessage) -> dict:
        try:
            existing = self.browse.source(source.session_id, source.source_id)
        except KeyError:
            result = self.write.remember(source)
            return {"status": "executed", "write": result}
        if existing != source:
            return {"status": "source_conflict", "error": "source_identity_conflict"}
        # The source can survive a partial or failed write. Its presence alone
        # establishes neither an earlier success nor permission to re-extract.
        return {"status": "source_already_present", "write": None}

    def export_lines(self, session_id: str, *, known_as_of: datetime, valid_on: date | None = None) -> tuple[str, ...]:
        """Export the selected view and its immutable source dependencies."""
        if known_as_of.utcoffset() is None:
            raise ValueError("export_cutoff_requires_timezone")
        request = BatchExportRequest(session_id=session_id, known_as_of=known_as_of, valid_on=valid_on)
        view = self.browse.browse(request)
        ids = {sid for record in view.records for sid in record.source_ids}
        sources = sorted(
            (self.browse.source(session_id, sid, known_as_of=known_as_of) for sid in ids),
            key=lambda source: (source.known_at, source.source_id),
        )
        metadata = BatchBrowseMetadata(format=FORMAT, kind="browse_metadata", request=request,
                                       scope="adopted_view_and_referenced_sources", view=view)
        return tuple(BatchFileLine(item).model_dump_json() for item in (metadata, *sources))
