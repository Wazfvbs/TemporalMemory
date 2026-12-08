"""The portable source JSONL and per-line batch receipt formats."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, RootModel

from temporal_memory_next.application.contracts import (
    ApplicationRecord, BrowseRequest, BrowseResult, OperationError, WriteResult,
)
from temporal_memory_next.memory.models import SourceMessage


BatchFormat = Literal["next-source-batch-v1"]
FORMAT = "next-source-batch-v1"


class BatchExportRequest(BrowseRequest):
    known_as_of: AwareDatetime


class BatchBrowseMetadata(ApplicationRecord):
    format: BatchFormat
    kind: Literal["browse_metadata"]
    request: BatchExportRequest
    scope: Literal["adopted_view_and_referenced_sources"]
    view: BrowseResult


class BatchFileLine(RootModel[SourceMessage | BatchBrowseMetadata]):
    """An original source or a review-only snapshot explicitly tied to its cutoff."""


class BatchReceiptRow(ApplicationRecord):
    line: int = Field(ge=1)


class MetadataRow(BatchReceiptRow):
    status: Literal["export_metadata"]


class InvalidInputRow(BatchReceiptRow):
    status: Literal["invalid_input"]
    error: str


class BatchSourceRow(BatchReceiptRow):
    source_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    message_at: AwareDatetime
    known_at: AwareDatetime


class ExecutedRow(BatchSourceRow):
    status: Literal["executed"]
    write: WriteResult


class PresentRow(BatchSourceRow):
    status: Literal["source_already_present"]
    write: None


class ConflictRow(BatchSourceRow):
    status: Literal["source_conflict"]
    error: Literal["source_identity_conflict"]


class ClientError(ApplicationRecord):
    code: str
    message: str


class FailedRow(BatchSourceRow):
    status: Literal["failed"]
    error: OperationError | ClientError
    write: WriteResult | None


BatchRow = Annotated[
    MetadataRow | InvalidInputRow | ExecutedRow | PresentRow | ConflictRow | FailedRow,
    Field(discriminator="status"),
]
RowStatus = Literal["export_metadata", "invalid_input", "executed", "source_already_present", "source_conflict", "failed"]
WriteStatus = Literal["completed", "partial", "needs_clarification", "incomplete"]
Count = Annotated[int, Field(ge=0)]


class BatchImportReport(ApplicationRecord):
    format: BatchFormat
    imported_at: AwareDatetime
    semantic_mode: Literal["mock", "unspecified"]
    rows: tuple[BatchRow, ...]
    counts: dict[RowStatus, Count]
    write_status_counts: dict[WriteStatus, Count]
