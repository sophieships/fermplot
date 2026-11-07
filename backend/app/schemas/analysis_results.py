"""Schemas for persisted analysis run APIs."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.core.listing import OffsetPage
from app.models.domain import AnalysisRunStatus


class AnalysisRunCreate(BaseModel):
    """Request to run and persist analysis for an uploaded file."""

    file_id: Optional[UUID] = None
    run_id: Optional[UUID] = None
    quality: Optional[str] = Field(
        default=None,
        description="Comma-separated quality values: good, suspect, bad.",
    )
    parameters: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def require_one_input(self) -> "AnalysisRunCreate":
        """Require exactly one analysis input selector."""
        if (self.file_id is None) == (self.run_id is None):
            raise ValueError("Provide exactly one of file_id or run_id")
        return self


class AnalysisResultRead(BaseModel):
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


class AnalysisRunRead(BaseModel):
    """Persisted analysis execution with nested results."""

    id: UUID
    uploaded_file_id: Optional[UUID] = None
    run_id: Optional[UUID] = None
    analysis_type: str
    method_version: str
    parameters: Optional[dict[str, Any]] = None
    input_query: Optional[dict[str, Any]] = None
    quality_filter: Optional[list[str]] = None
    selected_variables: Optional[dict[str, Any]] = None
    warnings: Optional[list[dict[str, Any]]] = None
    status: AnalysisRunStatus
    created_at: datetime
    created_by: Optional[str] = None
    results: list[AnalysisResultRead]


class AnalysisRunListResponse(OffsetPage):
    """Paginated list of analysis runs."""

    paging_after = "analysis_runs"
    analysis_runs: list[AnalysisRunRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool


class DerivedMetricRead(BaseModel):
    """Latest materialized derived metric for one run/result/method key."""

    id: UUID
    run_id: UUID
    analysis_run_id: Optional[UUID] = None
    analysis_result_id: Optional[UUID] = None
    result_type: str
    measurement_type_id: Optional[UUID] = None
    variable_code: Optional[str] = None
    variable_display_name: Optional[str] = None
    method_version: str
    version: int = Field(..., ge=1)
    lineage_hash: str
    current_lineage_hash: str
    stale: bool
    unit: Optional[str] = Field(
        default=None,
        # Never an empty string: the client schema refuses one.
        min_length=1,
        description=(
            "Unit of value_numeric. A growth rate is 1/h whatever the biomass unit is; a "
            "productivity and a yield are composed from the units the parent analysis run "
            "recorded for their roles. Null whenever value_numeric is null, and for a "
            "composed unit whose run recorded no unit for one of its roles."
        ),
    )
    value_numeric: Optional[float] = None
    value_json: Optional[dict[str, Any]] = None
    quality_filter: Optional[list[str]] = None
    computed_quality_filter: Optional[list[str]] = None
    created_at: datetime
    created_by: Optional[str] = None


class DerivedMetricListResponse(BaseModel):
    """Run-scoped latest derived metric response."""

    run_id: UUID
    requested_quality_filter: list[str]
    computed_quality_filters: list[list[str]] = Field(
        ...,
        description="Every filter the run has derived metrics under, newest first.",
    )
    current_lineage_hash: str
    metrics: list[DerivedMetricRead]
    total: int = Field(..., ge=0)


class DerivedMetricRecomputeRequest(BaseModel):
    """Request to recompute and materialize run derived metrics."""

    quality: Optional[str] = Field(
        default=None,
        description="Comma-separated quality values: good, suspect, bad.",
    )
    parameters: Optional[dict[str, Any]] = None


class DerivedMetricRecomputeResponse(BaseModel):
    """Derived metrics created by one recomputation."""

    analysis_run: AnalysisRunRead
    requested_quality_filter: list[str]
    current_lineage_hash: str
    metrics: list[DerivedMetricRead]
