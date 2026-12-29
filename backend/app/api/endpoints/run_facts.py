"""Read the global run fact catalogs and accept scoped run declarations."""

from collections.abc import Sequence
from functools import partial

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    parse_id_or_not_found,
    require_auth,
    require_idempotency_key,
    require_workspace_scientist,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.run_events import EventKind, OperationMode
from app.schemas.auth import Principal
from app.schemas.run_facts import RunEventUpdate, RunFactCodeRead, RunOperationModeUpdate
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import command_body
from app.services.run_commands import (
    declare_event_kind,
    declare_operation_mode,
    visible_event,
    visible_run,
)

router = APIRouter()

_PRECONDITIONS = {
    **refusal_responses(428, "If-Match is required", coded_refusal("precondition_required")),
    **refusal_responses(
        412,
        "If-Match names an earlier run data revision",
        coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
    ),
}


@router.get(
    "/event-kinds", response_model=list[RunFactCodeRead], dependencies=[Depends(require_auth)]
)
@limiter.limit(DATA_LIMIT)
def list_event_kinds(request: Request, db: Session = Depends(get_db)) -> Sequence[EventKind]:
    """List global event kinds in display order."""
    return db.scalars(select(EventKind).order_by(EventKind.position, EventKind.code)).all()


@router.get(
    "/operation-modes", response_model=list[RunFactCodeRead], dependencies=[Depends(require_auth)]
)
@limiter.limit(DATA_LIMIT)
def list_operation_modes(
    request: Request, db: Session = Depends(get_db)
) -> Sequence[OperationMode]:
    """List global operation modes in display order."""
    return db.scalars(
        select(OperationMode).order_by(OperationMode.position, OperationMode.code)
    ).all()


@router.patch(
    "/runs/{run_id}/events/{event_id}",
    responses={
        **_PRECONDITIONS,
        **validation_responses(
            coded_refusal("event_kind_unavailable", code_value=TEXT),
            coded_refusal("event_trigger_not_allowed"),
        ),
    },
)
@limiter.limit(WRITE_LIMIT)
def update_run_event(
    request: Request,
    response: Response,
    run_id: str,
    event_id: str,
    update: RunEventUpdate,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Set a run event's kind and trigger at the named run data revision."""
    scoped_event_id = parse_id_or_not_found(event_id)
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.event.update",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=partial(visible_event, event_id=scoped_event_id),
        path={"event_id": str(scoped_event_id)},
        body=command_body(update),
        precondition=if_match,
        change_reason=update.change_reason,
        change_reason_note=update.change_reason_note,
        handler=lambda context, scoped_id: declare_event_kind(
            db, context, scoped_id, scoped_event_id, update
        ),
    )


@router.put(
    "/runs/{run_id}/operation-mode",
    responses={
        **_PRECONDITIONS,
        **validation_responses(coded_refusal("operation_mode_unavailable", code_value=TEXT)),
    },
)
@limiter.limit(WRITE_LIMIT)
def update_operation_mode(
    request: Request,
    response: Response,
    run_id: str,
    update: RunOperationModeUpdate,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare a run's operation mode at the named run data revision."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.operation_mode.update",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(update),
        precondition=if_match,
        change_reason=update.change_reason,
        change_reason_note=update.change_reason_note,
        handler=lambda context, scoped_id: declare_operation_mode(db, context, scoped_id, update),
    )
