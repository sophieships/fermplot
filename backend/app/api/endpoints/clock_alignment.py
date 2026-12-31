"""A run's data sources with their clock alignment, and declaring and withdrawing it."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import coded_validation_responses
from app.auth import (
    active_workspace,
    require_auth,
    require_idempotency_key,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.clock_alignment import ClockAlignmentDeclare, RunDataSourceListResponse
from app.schemas.runs import RunCommandReceiptRead
from app.services.clock_alignment import (
    declare_clock_alignment,
    list_run_data_sources,
    visible_data_source,
    withdraw_clock_alignment,
)

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No data source in the active workspace has this id"}
}


@router.get(
    "/runs/{run_id}/data-sources",
    response_model=RunDataSourceListResponse,
    responses={404: {"description": "No run in the active workspace has this id"}},
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_data_sources(
    request: Request,
    run_id: UUID,
    limit: int = Query(100, ge=1, le=200),
    offset: Offset = 0,
    omission_offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunDataSourceListResponse:
    """List the run's data sources, oldest first, each with its clock alignment."""
    return list_run_data_sources(
        db,
        active_workspace(actor).id,
        run_id,
        limit=limit,
        offset=offset,
        omission_offset=omission_offset,
    )


@router.put(
    "/data-sources/{data_source_id}/clock-alignment",
    response_model=RunCommandReceiptRead,
    responses={
        **coded_validation_responses("clock_alignment_requires_relative_frame"),
        **_NOT_FOUND,
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def declare_data_source_clock_alignment(
    request: Request,
    response: Response,
    data_source_id: UUID,
    declaration: ClockAlignmentDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare that the zero of the source's elapsed time is the run's zero."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="data_source.clock_alignment.declare",
        target=("data_source_id", data_source_id),
        minimum_role="technician",
        visible=visible_data_source,
        body=declaration.model_dump(mode="json"),
        handler=lambda context, scoped_id: declare_clock_alignment(
            db, context, scoped_id, declaration.kind
        ),
    )


@router.delete(
    "/data-sources/{data_source_id}/clock-alignment",
    response_model=RunCommandReceiptRead,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def withdraw_data_source_clock_alignment(
    request: Request,
    response: Response,
    data_source_id: UUID,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Withdraw the source's declared clock alignment."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="data_source.clock_alignment.withdraw",
        target=("data_source_id", data_source_id),
        minimum_role="technician",
        visible=visible_data_source,
        handler=lambda context, scoped_id: withdraw_clock_alignment(db, context, scoped_id),
    )
