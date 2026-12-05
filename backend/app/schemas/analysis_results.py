"""Schemas for persisted analysis run APIs."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import Field

from app.core.listing import OffsetPage
from app.models.domain import AnalysisRunStatus
from app.schemas.common import ResponseModel


class AnalysisResultRead(ResponseModel):
    """Persisted output from one analysis calculation."""

    id: UUID
    analysis_run_id: UUID
    result_type: str
    measurement_type_id: Optional[UUID] = None
    variable_code: Optional[str] = None
    variable_display_name: Optional[str] = None
    scalar_outputs: Optional[dict[str, Any]] = None
    series_outputs: Optional[dict[str, Any]] = None
    window_outputs: Optional[dict[str, Any]] = None
    warnings: Optional[list[dict[str, Any]]] = None
    created_at: datetime


class AnalysisStudyResponseRead(ResponseModel):
    """Study and response labels for a retained execution published by a response job."""

    experiment_id: UUID
    experiment_name: str
    response_id: UUID
    response_label: str


class AnalysisRunRead(ResponseModel):
    """Persisted analysis execution with nested results."""

    id: UUID
    run_id: Optional[UUID] = None
    analysis_type: str
    method_version: str
    parameters: Optional[dict[str, Any]] = None
    input_query: Optional[dict[str, Any]] = None
    quality_filter: Optional[list[str]] = None
    warnings: Optional[list[dict[str, Any]]] = None
    status: AnalysisRunStatus
    created_at: datetime
    created_by: Optional[str] = None
    study_response: AnalysisStudyResponseRead | None = None
    older_execution_count: int = Field(default=0, ge=0)
    results: list[AnalysisResultRead]


class AnalysisRunListResponse(OffsetPage):
    """Paginated list of analysis runs."""

    paging_after = "analysis_runs"
    analysis_runs: list[AnalysisRunRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
