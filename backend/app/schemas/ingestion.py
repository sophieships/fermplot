"""Pydantic schemas for ingestion pipeline APIs."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas.bioprocess import ResolutionStatus
from app.services.run_data_revisions import DataRevision


class IngestionJobSummary(BaseModel):
    """Brief ingestion job info for list views."""

    id: str
    data_source_id: str
    status: str
    current_step: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


class IngestionJobDetail(BaseModel):
    """Full ingestion job details including per-step info."""

    id: str
    data_source_id: str
    run_id: str
    filename: Optional[str] = None
    status: str
    actor: str | None = None
    current_step: Optional[str] = None
    step_details: dict[str, Any] = Field(default_factory=dict)
    failure_kind: Optional[str] = None
    error_code: Optional[str] = None
    safe_error_message: Optional[str] = None
    retry_allowed: bool = False
    result: Optional["IngestionResult"] = None
    job_attempt: int = 0
    last_error_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class IngestionResult(BaseModel):
    """Terminal scientific result published atomically by the ingestion worker."""

    file_id: Optional[str] = None
    run_id: str
    data_revision: DataRevision
    filename: str
    rows_processed: int = Field(..., ge=0)
    columns_detected: list[str] = Field(default_factory=list)
    time_ranges: dict[str, list[float]] = Field(default_factory=dict)
    resolution_status: ResolutionStatus = Field(default_factory=ResolutionStatus)
    skipped_measurements: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class IngestionMutationResponse(IngestionJobDetail):
    """Successful reprocess job paired with its run revision."""

    run_id: str
    data_revision: DataRevision


class IngestionAcceptedResponse(IngestionJobSummary):
    """Durable queue identity returned by an asynchronous ingestion mutation."""

    run_id: str


class IngestionJobListItem(IngestionJobSummary):
    """Ingestion job with its run identity; filename is null when no uploaded file remains."""

    run_id: str
    run_name: str
    filename: Optional[str] = None
    # Bytes of the uploaded file, null for a source that is not a file upload or whose
    # file row has been cleared.
    file_size_bytes: Optional[int] = Field(default=None, ge=0)
    # Curated measurements landed from this job's uploaded file. Null -- not zero -- when
    # there is no file to count against, because "no rows" and "not applicable" are
    # different answers and the list has to be able to say which.
    row_count: Optional[int] = Field(default=None, ge=0)


class IngestionJobListResponse(BaseModel):
    """Paginated list of ingestion jobs."""

    jobs: list[IngestionJobListItem]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool


class RunIngestionHistoryResponse(BaseModel):
    """List of ingestion jobs for a run."""

    run_id: str
    jobs: list[IngestionJobSummary]
