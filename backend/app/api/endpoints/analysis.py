"""Endpoints for persisted analysis runs."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.authorization import (
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AnalysisResult, AnalysisRun
from app.schemas.analysis_results import (
    AnalysisResultRead,
    AnalysisRunListResponse,
    AnalysisRunRead,
)
from app.schemas.auth import Principal

router = APIRouter()


def _analysis_result_read(result: AnalysisResult) -> AnalysisResultRead:
    return AnalysisResultRead(
        id=result.id,
        analysis_run_id=result.analysis_run_id,
        result_type=result.result_type,
        measurement_type_id=result.measurement_type_id,
        variable_code=result.variable_code,
        variable_display_name=result.variable_display_name,
        scalar_outputs=result.scalar_outputs,
        series_outputs=result.series_outputs,
        window_outputs=result.window_outputs,
        warnings=result.warnings,
        created_at=result.created_at,
    )


def _analysis_run_read(analysis_run: AnalysisRun) -> AnalysisRunRead:
    return AnalysisRunRead(
        id=analysis_run.id,
        run_id=analysis_run.run_id,
        analysis_type=analysis_run.analysis_type,
        method_version=analysis_run.method_version,
        parameters=analysis_run.parameters,
        input_query=analysis_run.input_query,
        quality_filter=analysis_run.quality_filter,
        warnings=analysis_run.warnings,
        status=analysis_run.status,
        created_at=analysis_run.created_at,
        created_by=analysis_run.created_by,
        results=[_analysis_result_read(result) for result in analysis_run.results],
    )


@router.get(
    "/analysis-runs",
    response_model=AnalysisRunListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_analysis_runs(
    request: Request,
    run_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AnalysisRunListResponse:
    """List persisted analysis runs, optionally filtered by run."""
    query = scope_workspace_query(
        db.query(AnalysisRun),
        AnalysisRun.workspace_id,
        actor,
    )
    if run_id is not None:
        query = query.filter(AnalysisRun.run_id == run_id)
    total = query.count()
    runs = (
        query.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return AnalysisRunListResponse(
        analysis_runs=[_analysis_run_read(analysis_run) for analysis_run in runs],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(runs) < total,
    )


@router.get(
    "/analysis-runs/{analysis_run_id}",
    response_model=AnalysisRunRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_analysis_run(
    request: Request,
    analysis_run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AnalysisRunRead:
    """Get one persisted analysis run."""
    analysis_run = (
        scope_workspace_query(
            db.query(AnalysisRun),
            AnalysisRun.workspace_id,
            actor,
        )
        .filter(AnalysisRun.id == analysis_run_id)
        .first()
    )
    if analysis_run is None:
        raise workspace_not_found()
    return _analysis_run_read(analysis_run)
