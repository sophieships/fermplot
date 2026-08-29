"""Curation endpoints backed by the canonical correction service."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import CurationAction, Run
from app.schemas.auth import Principal
from app.schemas.curation import (
    CurationActionListResponse,
    CurationActionResponse,
    CurationMutationResponse,
    DataSourceColumnMetricRemapRequest,
    DeviationNoteRequest,
    EditValueRequest,
    MeasurementSelectionRequest,
    MetricRemapRequest,
    ReverseActionRequest,
)
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation_errors import CurationError, RemapMetricError
from app.services.run_data_revisions import bump_run_data_revisions

router = APIRouter()


def _correction_service(
    db: Session,
    actor: Principal,
) -> CorrectionService:
    if not workspace_enforcement_enabled():
        return CorrectionService(db)
    return CorrectionService(db, workspace_id=active_workspace(actor).id)


def _action_response(action: CurationAction) -> CurationActionResponse:
    """Build the public response shape for one curation action."""
    affected_ids = [
        UUID(str(measurement_id)) for measurement_id in (action.affected_measurement_ids or [])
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


def _mutation_response(db: Session, action: CurationAction) -> CurationMutationResponse:
    """Pair a correction with only the runs whose scientific state changed."""
    metadata = action.audit_target_metadata or {}
    raw_run_ids = metadata.get("changed_run_ids")
    if raw_run_ids is None:
        # Remap actions reprocess one source and already carry its authoritative run IDs.
        raw_run_ids = metadata.get("run_ids", [])
    run_ids = [UUID(str(run_id)) for run_id in raw_run_ids]
    revisions = bump_run_data_revisions(
        db,
        workspace_id=action.workspace_id,
        run_ids=run_ids,
    )
    return CurationMutationResponse(
        **_action_response(action).model_dump(),
        run_data_revisions=list(revisions),
    )


@router.post(
    "/curation/measurements/mark-invalid",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def mark_measurements_invalid(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as invalid through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).mark_invalid(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        response = _mutation_response(db, action)
        db.commit()
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/measurements/mark-suspect",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def mark_measurements_suspect(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Mark curated measurements as suspect through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).mark_suspect(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        response = _mutation_response(db, action)
        db.commit()
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/measurements/restore-quality",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def restore_measurement_quality(
    request: Request,
    payload: MeasurementSelectionRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Restore curated measurements to good quality through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).restore_quality(
            payload.measurement_ids,
            ctx=ctx,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        response = _mutation_response(db, action)
        db.commit()
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/measurements/deviation-note",
    response_model=CurationActionResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def add_deviation_note(
    request: Request,
    payload: DeviationNoteRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Record a ledger-only deviation note through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).add_deviation_note(
            payload.measurement_ids,
            ctx=ctx,
            note=payload.note,
            reason=payload.reason,
            selection_query=payload.selection_query,
        )
        db.commit()
    except CurationError:
        db.rollback()
        raise
    return _action_response(action)


@router.post(
    "/curation/measurements/{measurement_id}/edit-value",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def edit_measurement_value(
    request: Request,
    measurement_id: UUID,
    payload: EditValueRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Edit one curated measurement value through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).edit_value(
            measurement_id,
            ctx=ctx,
            reason=payload.reason,
            value_numeric=payload.value_numeric,
            value_text=payload.value_text,
            value_json=payload.value_json,
        )
        response = _mutation_response(db, action)
        db.commit()
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/metric-mappings/{mapping_id}/remap",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricRemapRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Remap one persisted metric mapping through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).remap_metric(
            mapping_id,
            ctx=ctx,
            reason=payload.reason,
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=payload.clear_unit,
            confirm_mapping=payload.confirm_mapping,
        )
        response = _mutation_response(db, action)
        db.commit()
    except RemapMetricError:
        db.commit()
        raise
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/data-sources/{data_source_id}/columns/remap-metric",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remap_data_source_column_metric(
    request: Request,
    data_source_id: UUID,
    payload: DataSourceColumnMetricRemapRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Remap the metric mapping for one data-source column."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).remap_data_source_column(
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
        response = _mutation_response(db, action)
        db.commit()
    except RemapMetricError:
        db.commit()
        raise
    except CurationError:
        db.rollback()
        raise
    return response


@router.post(
    "/curation/actions/{action_id}/reverse",
    response_model=CurationMutationResponse,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def reverse_curation_action(
    request: Request,
    action_id: UUID,
    payload: ReverseActionRequest,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Reverse a prior correction through CorrectionService."""
    ctx = AuditContext.from_request(request, actor)
    try:
        action = _correction_service(db, actor).reverse_action(
            action_id,
            ctx=ctx,
            reason=payload.reason,
        )
        response = _mutation_response(db, action)
        db.commit()
    except RemapMetricError:
        db.commit()
        raise
    except CurationError:
        db.rollback()
        raise
    return response


@router.get(
    "/runs/{run_id}/curation-actions",
    response_model=CurationActionListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_curation_actions(
    request: Request,
    run_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List curation actions affecting curated measurements in one run."""
    run = (
        db.get(Run, run_id)
        if not workspace_enforcement_enabled()
        else (
            scope_workspace_query(db.query(Run), Run.workspace_id, actor)
            .filter(Run.id == run_id)
            .first()
        )
    )
    if run is None:
        raise workspace_not_found("Run not found")

    query = db.query(CurationAction)
    if workspace_enforcement_enabled():
        query = scope_workspace_query(
            query,
            CurationAction.workspace_id,
            actor,
        )
    else:
        query = query.filter(CurationAction.workspace_id == run.workspace_id)
    query = query.filter(
        CurationAction.audit_target_metadata.contains({"run_ids": [str(run_id)]})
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
