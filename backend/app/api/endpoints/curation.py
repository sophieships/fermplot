"""Curation endpoints backed by the canonical correction service."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import CurationAction, Measurement, Run
from app.schemas.auth import Principal
from app.schemas.curation import (
    CurationActionListResponse,
    CurationActionResponse,
    DeviationNoteRequest,
    EditValueRequest,
    MeasurementSelectionRequest,
    ReverseActionRequest,
)
from app.services.correction_service import CorrectionService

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


@router.post("/curation/measurements/mark-invalid", response_model=CurationActionResponse)
@limiter.limit(WRITE_LIMIT)
async def mark_measurements_invalid(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as invalid through CorrectionService."""
    try:
        action = CorrectionService(db).mark_invalid(
            payload.measurement_ids,
            actor=actor,
            reason=payload.reason,
            request=request,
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
    try:
        action = CorrectionService(db).mark_suspect(
            payload.measurement_ids,
            actor=actor,
            reason=payload.reason,
            request=request,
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
    try:
        action = CorrectionService(db).restore_quality(
            payload.measurement_ids,
            actor=actor,
            reason=payload.reason,
            request=request,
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
    try:
        action = CorrectionService(db).add_deviation_note(
            payload.measurement_ids,
            actor=actor,
            note=payload.note,
            reason=payload.reason,
            request=request,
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
    try:
        action = CorrectionService(db).edit_value(
            measurement_id,
            actor=actor,
            reason=payload.reason,
            value_numeric=payload.value_numeric,
            value_text=payload.value_text,
            value_json=payload.value_json,
            request=request,
        )
        db.commit()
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
    try:
        action = CorrectionService(db).reverse_action(
            action_id,
            actor=actor,
            reason=payload.reason,
            request=request,
        )
        db.commit()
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

    measurement_ids = [
        str(row[0])
        for row in db.query(Measurement.id)
        .filter(Measurement.run_id == run_id)
        .all()
    ]
    if not measurement_ids:
        return CurationActionListResponse(
            run_id=run_id,
            total=0,
            actions=[],
            has_more=False,
        )

    filters = [
        CurationAction.affected_measurement_ids.contains([measurement_id])
        for measurement_id in measurement_ids
    ]
    query = db.query(CurationAction).filter(or_(*filters))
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
