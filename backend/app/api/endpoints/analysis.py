"""Endpoints for analysis routines on uploaded bioprocess data."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import (
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.quality import normalize_quality_filter, parse_quality_filter
from app.core.rate_limit import DATA_LIMIT, QUERY_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AnalysisRun, Run, UploadedFile
from app.schemas.analysis_results import (
    AnalysisResultRead,
    AnalysisRunCreate,
    AnalysisRunListResponse,
    AnalysisRunRead,
    DerivedMetricListResponse,
    DerivedMetricRead,
    DerivedMetricRecomputeRequest,
    DerivedMetricRecomputeResponse,
)
from app.schemas.auth import Principal
from app.services.analysis_errors import (
    AnalysisError,
    AnalysisNotFoundError,
    AnalysisValidationError,
)
from app.services.audit_context import AuditContext
from app.services.analysis_results import AnalysisService, DEFAULT_QUALITY_FILTER
from app.services.derived_metrics import (
    DerivedMetricRead as ServiceMetricRead,
    DerivedMetricService,
    value_unit,
)

router = APIRouter()
analysis_service = AnalysisService()
derived_metric_service = DerivedMetricService(analysis_service=analysis_service)


def _analysis_http_error(exc: AnalysisError) -> HTTPException:
    status_code = 404 if isinstance(exc, AnalysisNotFoundError) else 422
    return HTTPException(status_code=status_code, detail=str(exc))


def _parse_quality(quality: str | None) -> tuple[str, ...] | None:
    try:
        return parse_quality_filter(quality)
    except ValueError as exc:
        raise AnalysisValidationError(str(exc)) from exc


def _get_file_or_raise(
    db: Session,
    file_id: str | UUID,
    actor: Principal,
) -> UploadedFile:
    file_record = (
        scope_workspace_query(
            db.query(UploadedFile),
            UploadedFile.workspace_id,
            actor,
        )
        .filter(UploadedFile.id == file_id)
        .first()
    )
    if not file_record:
        if workspace_enforcement_enabled():
            raise workspace_not_found(f"File {file_id} not found")
        raise AnalysisNotFoundError("File", str(file_id))
    return file_record


def _get_run_or_raise(db: Session, run_id: UUID, actor: Principal) -> Run:
    run_record = (
        db.get(Run, run_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(db.query(Run), Run.workspace_id, actor)
            .filter(Run.id == run_id)
            .first()
        )
    )
    if run_record is None:
        if workspace_enforcement_enabled():
            raise workspace_not_found(f"Run {run_id} not found")
        raise AnalysisNotFoundError("Run", str(run_id))
    return run_record


def _analysis_result_read(result) -> AnalysisResultRead:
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
        uploaded_file_id=analysis_run.uploaded_file_id,
        run_id=analysis_run.run_id,
        analysis_type=analysis_run.analysis_type,
        method_version=analysis_run.method_version,
        parameters=analysis_run.parameters,
        input_query=analysis_run.input_query,
        input_measurement_ids=analysis_run.input_measurement_ids,
        quality_filter=analysis_run.quality_filter,
        selected_variables=analysis_run.selected_variables,
        warnings=analysis_run.warnings,
        status=analysis_run.status,
        created_at=analysis_run.created_at,
        created_by=analysis_run.created_by,
        results=[_analysis_result_read(result) for result in analysis_run.results],
    )


def _derived_metric_read(read: ServiceMetricRead) -> DerivedMetricRead:
    metric = read.metric
    return DerivedMetricRead(
        id=metric.id,
        run_id=metric.run_id,
        analysis_run_id=metric.analysis_run_id,
        analysis_result_id=metric.analysis_result_id,
        result_type=metric.result_type,
        measurement_type_id=metric.measurement_type_id,
        variable_code=metric.variable_code,
        variable_display_name=metric.variable_display_name,
        method_version=metric.method_version,
        version=metric.version,
        lineage_hash=metric.lineage_hash,
        current_lineage_hash=read.current_lineage_hash,
        stale=read.stale,
        # The unit labels `value_numeric`, so a row that produced no number carries none.
        # `growth_rate` is `1/h` by construction even when the calculation failed, and a
        # unit beside a null value would invite clients to read it as "dimensionless".
        unit=read.unit if metric.value_numeric is not None else None,
        value_numeric=metric.value_numeric,
        value_json=metric.value_json,
        quality_filter=metric.quality_filter,
        computed_quality_filter=(
            list(read.computed_quality_filter) if read.computed_quality_filter is not None else None
        ),
        input_measurement_ids=metric.input_measurement_ids,
        created_at=metric.created_at,
        created_by=metric.created_by,
    )


@router.post(
    "/analyze/{file_id}",
)
@limiter.limit(QUERY_LIMIT)
async def analyze_data(
    request: Request,
    file_id: str,
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Run growth, yield, and peak analyses for an uploaded file."""
    try:
        file_record = _get_file_or_raise(db, file_id, actor)
        quality_filter = _parse_quality(quality)
        ctx = AuditContext.from_request(request, actor)
        execution = analysis_service.run_file_analysis(
            db,
            file_record=file_record,
            quality_filter=quality_filter,
            parameters={"compatibility_endpoint": "/api/analyze/{file_id}"},
            ctx=ctx,
        )
    except AnalysisError as exc:
        raise _analysis_http_error(exc) from exc
    return execution.legacy_response


@router.post(
    "/analysis-runs",
    response_model=AnalysisRunRead,
)
@limiter.limit(QUERY_LIMIT)
async def create_analysis_run(
    request: Request,
    payload: AnalysisRunCreate,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Run and persist analysis for an uploaded file."""
    try:
        quality_filter = _parse_quality(payload.quality)
        ctx = AuditContext.from_request(request, actor)
        if payload.run_id is not None:
            run_record = _get_run_or_raise(db, payload.run_id, actor)
            execution = analysis_service.run_run_analysis(
                db,
                run_record=run_record,
                quality_filter=quality_filter,
                parameters=payload.parameters,
                ctx=ctx,
            )
        else:
            file_record = _get_file_or_raise(db, payload.file_id, actor)
            execution = analysis_service.run_file_analysis(
                db,
                file_record=file_record,
                quality_filter=quality_filter,
                parameters=payload.parameters,
                ctx=ctx,
            )
    except AnalysisError as exc:
        raise _analysis_http_error(exc) from exc
    return _analysis_run_read(execution.analysis_run)


@router.get(
    "/analysis-runs",
    response_model=AnalysisRunListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def list_analysis_runs(
    request: Request,
    file_id: UUID | None = Query(None),
    run_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List persisted analysis runs, optionally filtered by file and/or run."""
    query = scope_workspace_query(
        db.query(AnalysisRun),
        AnalysisRun.workspace_id,
        actor,
    )
    if file_id is not None:
        query = query.filter(AnalysisRun.uploaded_file_id == file_id)
    if run_id is not None:
        query = query.filter(AnalysisRun.run_id == run_id)
    total = query.count()
    runs = query.order_by(AnalysisRun.created_at.desc()).offset(offset).limit(limit).all()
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
async def get_analysis_run(
    request: Request,
    analysis_run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get one persisted analysis run."""
    analysis_run = (
        db.get(AnalysisRun, analysis_run_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(
                db.query(AnalysisRun),
                AnalysisRun.workspace_id,
                actor,
            )
            .filter(AnalysisRun.id == analysis_run_id)
            .first()
        )
    )
    if analysis_run is None:
        raise workspace_not_found(f"Analysis run {analysis_run_id} not found")
    return _analysis_run_read(analysis_run)


@router.get(
    "/runs/{run_id}/derived-metrics",
    response_model=DerivedMetricListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
async def list_run_derived_metrics(
    request: Request,
    run_id: UUID,
    quality: str | None = Query(None, description="Comma-separated quality values."),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List latest materialized derived metrics for one run."""
    try:
        run_record = (
            db.get(Run, run_id)
            if not workspace_enforcement_enabled()
            else (
                scope_workspace_query(db.query(Run), Run.workspace_id, actor)
                .filter(Run.id == run_id)
                .first()
            )
        )
        if run_record is None:
            raise workspace_not_found(f"Run {run_id} not found")
        quality_filter = _parse_quality(quality)
        requested_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        reads = derived_metric_service.latest_for_run(
            db,
            run_id=run_id,
            quality_filter=requested_quality_filter,
            workspace_id=(
                run_record.workspace_id if workspace_enforcement_enabled() else None
            ),
        )
    except AnalysisError as exc:
        raise _analysis_http_error(exc) from exc
    current_hash = (
        reads[0].current_lineage_hash
        if reads
        else derived_metric_service.current_lineage_hash(
            db,
            run_id=run_id,
            quality_filter=requested_quality_filter,
            workspace_id=(
                run_record.workspace_id if workspace_enforcement_enabled() else None
            ),
        )
    )
    return DerivedMetricListResponse(
        run_id=run_id,
        requested_quality_filter=list(requested_quality_filter),
        current_lineage_hash=current_hash,
        metrics=[_derived_metric_read(read) for read in reads],
        total=len(reads),
    )


@router.post(
    "/runs/{run_id}/derived-metrics/recompute",
    response_model=DerivedMetricRecomputeResponse,
)
@limiter.limit(QUERY_LIMIT)
async def recompute_run_derived_metrics(
    request: Request,
    run_id: UUID,
    payload: DerivedMetricRecomputeRequest | None = None,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Recompute analysis outputs and append derived metric versions."""
    payload = payload or DerivedMetricRecomputeRequest()
    try:
        run_record = _get_run_or_raise(db, run_id, actor)
        quality_filter = _parse_quality(payload.quality)
        ctx = AuditContext.from_request(request, actor)
        recompute = derived_metric_service.recompute_run(
            db,
            run_record=run_record,
            quality_filter=quality_filter,
            parameters=payload.parameters,
            ctx=ctx,
        )
    except AnalysisError as exc:
        raise _analysis_http_error(exc) from exc
    reads = [
        ServiceMetricRead(
            metric=metric,
            stale=False,
            current_lineage_hash=recompute.current_lineage_hash,
            requested_quality_filter=recompute.requested_quality_filter,
            computed_quality_filter=normalize_quality_filter(metric.quality_filter),
            # The run that just produced these rows is in hand, so the unit comes straight
            # from it rather than through the list read's parent-run lookup — and so this
            # path never exercises that lookup's damage reporting, having just written the
            # snapshot it reads.
            unit=value_unit(
                metric.result_type,
                recompute.analysis_run.selected_variables,
                analysis_run_id=recompute.analysis_run.id,
            ),
        )
        for metric in recompute.metrics
    ]
    return DerivedMetricRecomputeResponse(
        analysis_run=_analysis_run_read(recompute.analysis_run),
        requested_quality_filter=list(recompute.requested_quality_filter),
        current_lineage_hash=recompute.current_lineage_hash,
        metrics=[_derived_metric_read(read) for read in reads],
    )
