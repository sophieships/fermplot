"""Declare and withdraw the clock alignment of an elapsed-time data source."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import coded_validation_responses
from app.core.auth import require_auth
from app.core.authorization import require_workspace_technician
from app.core.commands import require_idempotency_key
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.clock_alignment import ClockAlignmentDeclare
from app.schemas.runs import RunCommandReceiptRead
from app.services.clock_alignment import (
    declare_clock_alignment,
    visible_data_source,
    withdraw_clock_alignment,
)

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No data source in the active workspace has this id"}
}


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
):
    """Declare that the zero of the source's elapsed time is the run's zero."""
    return run_command(
        request, response, db, actor, key,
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
):
    """Withdraw the source's declared clock alignment."""
    return run_command(
        request, response, db, actor, key,
        operation="data_source.clock_alignment.withdraw",
        target=("data_source_id", data_source_id),
        minimum_role="technician",
        visible=visible_data_source,
        handler=lambda context, scoped_id: withdraw_clock_alignment(db, context, scoped_id),
    )
