"""Pydantic schemas for ingestion pipeline APIs."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.ingestion_status import IngestionJobStatus
from app.core.listing import OffsetPage
from app.schemas.audit import ChangeReasonPayload
from app.schemas.bioprocess import ResolutionStatus
from app.schemas.common import ResponseModel
from app.schemas.data_revision import DataRevision
from app.schemas.upload_destination import BoundUploadDestination


class ReprocessPayload(ChangeReasonPayload):
    """Optionally reuse one confirmed mapping for identical unassigned columns."""

    apply_mapping_to_layout: UUID | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class IngestionJobSummary(ResponseModel):
    """Brief ingestion job info for list views."""

    id: str
    data_source_id: str
    status: IngestionJobStatus
    current_step: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


class IngestionJobDetail(ResponseModel):
    """Full ingestion job details including per-step info."""

    id: str
    data_source_id: str
    run_id: str
    filename: Optional[str] = None
    status: IngestionJobStatus
    actor: str | None = None
    current_step: Optional[str] = None
    step_details: dict[str, Any] = Field(default_factory=dict)
    failure_kind: Optional[str] = None
    error_code: Optional[str] = None
    safe_error_message: Optional[str] = None
    removed: bool = False
    retry_allowed: bool = False
    result: Optional["IngestionResult"] = None
    curation_action_id: str | None = None
    job_attempt: int = 0
    last_error_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class IngestionResult(ResponseModel):
    """Terminal scientific result published atomically by the ingestion worker."""

    file_id: Optional[str] = None
    run_id: str
    data_revision: DataRevision
    filename: str
    rows_processed: int = Field(..., ge=0)
    omitted_readings: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    columns_detected: list[str] = Field(default_factory=list)
    time_ranges: dict[str, list[float]] = Field(default_factory=dict)
    resolution_status: ResolutionStatus = Field(default_factory=ResolutionStatus)
    skipped_measurements: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    excel_time_rows: tuple[int, int] | None = None
    destination: BoundUploadDestination | None = None


class IngestionAcceptedResponse(IngestionJobSummary):
    """Durable queue identity returned by an asynchronous ingestion mutation."""

    run_id: str


class IngestionJobListItem(IngestionJobSummary, ResponseModel):
    """Ingestion job with its run identity; filename is null when no uploaded file remains."""

    run_id: str
    run_name: str
    filename: Optional[str] = None
    file_size_bytes: Optional[int] = Field(default=None, ge=0)
    row_count: Optional[int] = Field(default=None, ge=0)
    rows_processed: Optional[int] = Field(default=None, ge=0)
    samples_created: Optional[int] = Field(default=None, ge=0)
    assay_results_created: Optional[int] = Field(default=None, ge=0)


class IngestionJobListResponse(OffsetPage):
    """Paginated list of ingestion jobs."""

    paging_after = "jobs"
    jobs: list[IngestionJobListItem]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool


class RunIngestionHistoryResponse(BaseModel):
    """List of ingestion jobs for a run."""

    run_id: str
    jobs: list[IngestionJobSummary]
