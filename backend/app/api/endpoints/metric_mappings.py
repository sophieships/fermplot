"""Metric mapping review endpoints."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.metric_mapping_views import (
    build_single_mapping_response,
    list_mappings_for_data_sources,
)
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.commands import (
    apply_receipt_headers,
    optional_idempotency_key,
    require_idempotency_key,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import DataSource, Run
from app.schemas.auth import Principal
from app.schemas.metric_mappings import (
    MappingConfirmationState,
    MappingResolutionMethod,
    MetricMappingConfirmRequest,
    MetricMappingListResponse,
    MetricMappingRead,
    MetricMappingUpdate,
)
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    command_body,
)
from app.services.metric_mapping_commands import (
    confirm_mapping,
    update_mapping,
    visible_mapping,
)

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
    offset: Offset = 0,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> MetricMappingListResponse:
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
    offset: Offset = 0,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> MetricMappingListResponse:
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


def _mapping_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    key: str | None,
    *,
    operation: str,
    mapping_id: UUID,
    body: dict[str, Any],
    handler: Callable[[CommandContext], CommandResult],
) -> MetricMappingRead:
    """Run one mapping write on the scoped runner and answer the mapping as it now stands.

    The response is read after the commit, outside the command budget, because the raw
    source context it aggregates grows with the source.
    """
    workspace_id = active_workspace(actor).id

    def check_visibility() -> None:
        visible_mapping(db, workspace_id, mapping_id)

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            path={"mapping_id": str(mapping_id)},
            body=body,
        ),
        handler=handler,
        check_visibility=check_visibility,
        minimum_role="technician",
        capability=None,
    )
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    return build_single_mapping_response(db, visible_mapping(db, workspace_id, mapping_id))


@router.patch(
    "/metric-mappings/{mapping_id}",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def update_metric_mapping(
    request: Request,
    response: Response,
    mapping_id: UUID,
    payload: MetricMappingUpdate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> MetricMappingRead:
    """Update a persisted mapping to existing metric/unit identities."""
    return _mapping_command(
        request,
        response,
        db,
        actor,
        key,
        operation="metric_mapping.update",
        mapping_id=mapping_id,
        body=command_body(payload),
        handler=lambda context: update_mapping(db, context, mapping_id, payload),
    )


@router.post(
    "/metric-mappings/{mapping_id}/confirm",
    response_model=MetricMappingRead,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def confirm_metric_mapping(
    request: Request,
    response: Response,
    mapping_id: UUID,
    payload: MetricMappingConfirmRequest | None = None,
    key: str | None = Depends(optional_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> MetricMappingRead:
    """Confirm a mapping so data-source reprocess preserves it."""
    note = payload.note if payload else None
    return _mapping_command(
        request,
        response,
        db,
        actor,
        key,
        operation="metric_mapping.confirm",
        mapping_id=mapping_id,
        body={"note": note},
        handler=lambda context: confirm_mapping(db, context, mapping_id, note),
    )
