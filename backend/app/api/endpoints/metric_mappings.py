"""Metric mapping review endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.metric_mapping_views import (
    build_single_mapping_response,
    candidate_codes,
    get_mapping_or_404,
    list_mappings_for_data_sources,
)
from app.core.auth import require_auth
from app.core.authorization import (
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    AuditAction,
    DataSource,
    MeasurementType,
    MetricMapping,
    Run,
    TargetType,
    Unit,
    UnitResolutionState,
)
from app.schemas.auth import Principal
from app.schemas.metric_mappings import (
    MappingConfirmationState,
    MappingResolutionMethod,
    MetricMappingConfirmRequest,
    MetricMappingListResponse,
    MetricMappingRead,
    MetricMappingUpdate,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import mapping_snapshot
from app.services.unit_resolution import load_unit_resolver

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get(
    "/runs/{run_id}/metric-mappings",
    response_model=MetricMappingListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_metric_mappings(
    request: Request,
    run_id: UUID,
    confirmation_state: MappingConfirmationState = Query("all"),
    resolution_method: MappingResolutionMethod | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List reviewable metric mappings for every data source in a run."""
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, principal)
        .filter(Run.id == run_id)
        .first()
    )
    if run is None:
        raise workspace_not_found()
    data_sources = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.run_id == run_id)
        .all()
    )
    return list_mappings_for_data_sources(
        db=db,
        data_source_ids=[data_source.id for data_source in data_sources],
        confirmation_state=confirmation_state,
        resolution_method=resolution_method,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/data-sources/{data_source_id}/metric-mappings",
    response_model=MetricMappingListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_data_source_metric_mappings(
    request: Request,
    data_source_id: UUID,
    confirmation_state: MappingConfirmationState = Query("all"),
    resolution_method: MappingResolutionMethod | None = Query(None),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List reviewable metric mappings for one data source."""
    data_source = (
        scope_workspace_query(db.query(DataSource), DataSource.workspace_id, principal)
        .filter(DataSource.id == data_source_id)
        .first()
    )
    if data_source is None:
        raise workspace_not_found()
    return list_mappings_for_data_sources(
        db=db,
        data_source_ids=[data_source.id],
        confirmation_state=confirmation_state,
        resolution_method=resolution_method,
        limit=limit,
        offset=offset,
    )


def _adopt_operator_unit(mapping: MetricMapping, unit: Unit) -> bool:
    """Record an operator's chosen unit on a mapping, and say whether anything changed.

    The state is rewritten even when the unit is the one already assumed, so confirming
    an `absent_default` guess stops the rows claiming a metric-default assumption.
    """
    resolved = UnitResolutionState.RESOLVED.value
    if mapping.unit_id == unit.id and mapping.unit_resolution == resolved:
        return False
    mapping.unit_id = unit.id
    mapping.unit_resolution = resolved
    return True


@router.patch(
    "/metric-mappings/{mapping_id}",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricMappingUpdate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Update a persisted mapping to existing metric/unit identities."""
    mapping = get_mapping_or_404(db, mapping_id, actor)
    before = mapping_snapshot(
        mapping,
        metric=db.get(MeasurementType, mapping.measurement_type_id),
        unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
    )
    changed = False
    identity_changed = False

    if payload.measurement_type_code is not None:
        metric = (
            db.query(MeasurementType)
            .filter(
                MeasurementType.code == payload.measurement_type_code,
                MeasurementType.is_active.is_(True),
            )
            .first()
        )
        if metric is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Active metric '{payload.measurement_type_code}' not found",
            )
        if mapping.measurement_type_id != metric.id:
            mapping.measurement_type_id = metric.id
            changed = True
            identity_changed = True

    if payload.unit_id is not None:
        unit = db.get(Unit, payload.unit_id)
        if unit is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unit {payload.unit_id} not found",
            )
        unit_changed = _adopt_operator_unit(mapping, unit)
        changed = changed or unit_changed
        identity_changed = identity_changed or unit_changed
    elif payload.unit_symbol is not None:
        unit = load_unit_resolver(db).resolve(payload.unit_symbol).unit
        if unit is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unit '{payload.unit_symbol}' not found",
            )
        unit_changed = _adopt_operator_unit(mapping, unit)
        changed = changed or unit_changed
        identity_changed = identity_changed or unit_changed
    elif payload.clear_unit and (
        mapping.unit_id is not None
        or mapping.unit_resolution != UnitResolutionState.ABSENT.value
    ):
        mapping.unit_id = None
        mapping.unit_resolution = UnitResolutionState.ABSENT.value
        changed = True
        identity_changed = True

    if (
        payload.resolution_method is not None
        and mapping.resolution_method != payload.resolution_method
    ):
        mapping.resolution_method = payload.resolution_method
        changed = True
    elif identity_changed and mapping.resolution_method != "manual":
        mapping.resolution_method = "manual"
        changed = True

    if payload.confidence is not None and mapping.confidence != payload.confidence:
        mapping.confidence = payload.confidence
        changed = True
    if payload.candidates is not None and payload.candidates != candidate_codes(mapping):
        mapping.candidates_json = payload.candidates
        changed = True
    if payload.confirm and mapping.measurement_type_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unresolved mappings must be assigned a metric before confirmation",
        )
    if payload.confirm and not mapping.is_confirmed:
        mapping.is_confirmed = True
        changed = True

    if changed:
        ctx = AuditContext.from_request(request, actor)
        source = db.get(DataSource, mapping.data_source_id)
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.METRIC_MAPPING,
            target_id=str(mapping.id),
            before=before,
            after=mapping_snapshot(
                mapping,
                metric=db.get(MeasurementType, mapping.measurement_type_id),
                unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
            ),
            workspace_id=source.workspace_id if source is not None else None,
        )
        db.commit()
        db.refresh(mapping)

    return build_single_mapping_response(db, mapping)


@router.post(
    "/metric-mappings/{mapping_id}/confirm",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def confirm_metric_mapping(
    request: Request,
    mapping_id: UUID,
    payload: MetricMappingConfirmRequest | None = None,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Confirm a mapping so data-source reprocess preserves it."""
    mapping = get_mapping_or_404(db, mapping_id, actor)
    if mapping.measurement_type_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unresolved mappings must be assigned a metric before confirmation",
        )
    before = mapping_snapshot(
        mapping,
        metric=db.get(MeasurementType, mapping.measurement_type_id),
        unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
    )
    if not mapping.is_confirmed:
        ctx = AuditContext.from_request(request, actor)
        source = db.get(DataSource, mapping.data_source_id)
        mapping.is_confirmed = True
        after: dict[str, object] = dict(
            mapping_snapshot(
                mapping,
                metric=db.get(MeasurementType, mapping.measurement_type_id),
                unit=db.get(Unit, mapping.unit_id) if mapping.unit_id else None,
            )
        )
        if payload and payload.note:
            after["note"] = payload.note
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.REVIEW,
            target_type=TargetType.METRIC_MAPPING,
            target_id=str(mapping.id),
            before=before,
            after=after,
            workspace_id=source.workspace_id if source is not None else None,
        )
        db.commit()
        db.refresh(mapping)
    return build_single_mapping_response(db, mapping)
