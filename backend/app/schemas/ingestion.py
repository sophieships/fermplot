"""Pydantic schemas for ingestion pipeline APIs."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class StepDetail(BaseModel):
    """Per-step timing and counts from a pipeline run."""

    elapsed_seconds: float = 0.0
    rows_parsed: Optional[int] = None
    rows_normalized: Optional[int] = None
    columns_resolved: Optional[int] = None
    rows_validated: Optional[int] = None
    rows_flagged: Optional[int] = None
    rows_curated: Optional[int] = None
    skipped_non_numeric: Optional[int] = None
    skipped_time_parsing: Optional[int] = None
    file_path: Optional[str] = None
    checksum: Optional[str] = None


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
    status: str
    actor: str | None = None
    current_step: Optional[str] = None
    step_details: dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    error_detail: Optional[dict[str, Any]] = None
    job_attempt: int = 0
    last_error_at: Optional[datetime] = None
    last_error_type: Optional[str] = None
    last_error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class IngestionJobListItem(IngestionJobSummary):
    """Ingestion job enriched with its run and source-file context.

    Attributes:
        run_id: Run owning the job's data source.
        run_name: Display name of that run.
        filename: Uploaded file behind the data source, when one exists.
    """

    run_id: str
    run_name: str
    filename: Optional[str] = None


class IngestionJobListResponse(BaseModel):
    """Paginated workspace-wide ingestion job list.

    Attributes:
        jobs: Jobs on the requested page, newest first.
        total: Jobs matching the filters across all pages.
        limit: Page size applied.
        offset: Page offset applied.
        has_more: Whether further pages remain.
    """

    jobs: list[IngestionJobListItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class RunIngestionHistoryResponse(BaseModel):
    """List of ingestion jobs for a run."""

    run_id: str
    jobs: list[IngestionJobSummary]
