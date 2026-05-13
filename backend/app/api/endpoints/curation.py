"""Curation endpoints backed by the canonical correction service."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import CurationAction, Run
from app.schemas.auth import Principal
from app.schemas.curation import (
    CurationActionListResponse,
    CurationActionResponse,
    DataSourceColumnMetricRemapRequest,
    DeviationNoteRequest,
    EditValueRequest,
    MeasurementSelectionRequest,
    MetricRemapRequest,
    ReverseActionRequest,
)
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService, RemapMetricError

router = APIRouter()


def _action_response(action: CurationAction) -> CurationActionResponse:
    """Build the public response shape for one curation action."""
    affected_ids = [
        UUID(str(measurement_id))
        for measurement_id in (action.affected_measurement_ids or [])
    ]
    return CurationActionResponse(
        id=action.id,
        action_type=action.action_type,
        status=action.status,
        actor=action.actor,
        reason=action.reason,
        note=action.note,
        affected_count=len(affected_ids),
        affected_measurement_ids=affected_ids,
        selection_query=action.selection_query,
        before_state=action.before_state,
        after_state=action.after_state,
        audit_target_metadata=action.audit_target_metadata,
        reversed_action_id=action.reversed_action_id,
        reversed_by_action_id=action.reversed_by_action_id,
        created_at=action.created_at,
        updated_at=action.updated_at,
    )


def _service_error(exc: ValueError) -> HTTPException:
    """Translate service validation errors to HTTP responses."""
    detail = str(exc)
    status_code = (
        status.HTTP_404_NOT_FOUND
        if detail.endswith("not found")
        else status.HTTP_422_UNPROCESSABLE_CONTENT
    )
    return HTTPException(status_code=status_code, detail=detail)


def _remap_error(exc: RemapMetricError) -> HTTPException:
    """Translate failed remap/reprocess attempts with traceable action metadata."""
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "code": f"{exc.action.action_type}_reprocess_failed",
            "message": str(exc),
            "curation_action_id": str(exc.action.id),
            "status": exc.action.status,
        },
    )


@router.post("/curation/measurements/mark-invalid", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def mark_measurements_invalid(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as invalid through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).mark_invalid(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post("/curation/measurements/mark-suspect", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def mark_measurements_suspect(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as suspect through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).mark_suspect(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post("/curation/measurements/restore-quality", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def restore_measurement_quality(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Restore curated measurements to good quality through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).restore_quality(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post("/curation/measurements/deviation-note", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def add_deviation_note(
    request: Request,
    payload: DeviationNoteRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Record a ledger-only deviation note through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).add_deviation_note(
            payload.measurement_ids,
            ctx=ctx,
            note=payload.note,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post(
    "/curation/measurements/{measurement_id}/edit-value",
    response_model=CurationActionResponse,
)
@limiter.limit(WRITE_LIMIT)
async def edit_measurement_value(
    request: Request,
    measurement_id: UUID,
    payload: EditValueRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Edit one curated measurement value through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).edit_value(
            measurement_id,
            ctx=ctx,
            reason=payload.reason,
            value_numeric=payload.value_numeric,
            value_text=payload.value_text,
            value_json=payload.value_json,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post(
    "/curation/metric-mappings/{mapping_id}/remap",
    response_model=CurationActionResponse,
)
@limiter.limit(WRITE_LIMIT)
async def remap_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricRemapRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Remap one persisted metric mapping through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).remap_metric(
            mapping_id,
            ctx=ctx,
            reason=payload.reason,
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=payload.clear_unit,
            confirm_mapping=payload.confirm_mapping,
        )
        db.commit()
    except RemapMetricError as exc:
        db.commit()
        raise _remap_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post(
    "/curation/data-sources/{data_source_id}/columns/remap-metric",
    response_model=CurationActionResponse,
)
@limiter.limit(WRITE_LIMIT)
async def remap_data_source_column_metric(
    request: Request,
    data_source_id: UUID,
    payload: DataSourceColumnMetricRemapRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Remap the metric mapping for one data-source column."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).remap_data_source_column(
            data_source_id,
            payload.column_name,
            ctx=ctx,
            reason=payload.reason,
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=payload.clear_unit,
            confirm_mapping=payload.confirm_mapping,
        )
        db.commit()
    except RemapMetricError as exc:
        db.commit()
        raise _remap_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.post("/curation/actions/{action_id}/reverse", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def reverse_curation_action(
    request: Request,
    action_id: UUID,
    payload: ReverseActionRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Reverse a prior correction through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = CorrectionService(db).reverse_action(
            action_id,
            ctx=ctx,
            reason=payload.reason,
        )
        db.commit()
    except RemapMetricError as exc:
        db.commit()
        raise _remap_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise _service_error(exc) from exc
    return _action_response(action)


@router.get("/runs/{run_id}/curation-actions", response_model=CurationActionListResponse)
@limiter.limit(DATA_LIMIT)
async def list_run_curation_actions(
    request: Request,
    run_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List curation actions affecting curated measurements in one run."""
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    query = db.query(CurationAction).filter(
        CurationAction.audit_target_metadata.contains(
            {"run_ids": [str(run_id)]},
        )
    )
    total = query.count()
    actions = (
        query.order_by(CurationAction.created_at.desc(), CurationAction.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return CurationActionListResponse(
        run_id=run_id,
        total=total,
        actions=[_action_response(action) for action in actions],
        has_more=offset + len(actions) < total,
    )
