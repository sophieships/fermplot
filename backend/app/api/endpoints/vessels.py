"""Workspace vessel records and assignment of a vessel to a run."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import run_command, run_scoped_command, versioned_command_response
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    optional_idempotency_key,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import NO_STORE, versioned_etag
from app.schemas.auth import Principal
from app.schemas.runs import RunCommandReceiptRead
from app.schemas.vessels import (
    RunScaleRead,
    RunVesselSet,
    VesselFields,
    VesselPage,
    VesselRead,
    VesselReceipt,
    VesselResult,
)
from app.services import vessels
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    command_body,
)
from app.services.run_commands import visible_run
from app.services.scale_windows import read_scale_window

router = APIRouter()
_Viewer = Annotated[Principal, Depends(require_workspace_viewer)]
_Scientist = Annotated[Principal, Depends(require_workspace_scientist)]
_Db = Annotated[Session, Depends(get_db)]
_ScientificDb = Annotated[Session, Depends(get_scientific_db, scope="function")]
_OptionalKey = Annotated[str | None, Depends(optional_idempotency_key)]
_PRECONDITIONS = {
    **refusal_responses(
        412,
        "The vessel revision has changed",
        coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
    ),
    **refusal_responses(428, "If-Match is required", coded_refusal("precondition_required")),
}


def _write(
    request: Request,
    response: Response,
    actor: Principal,
    db: Session,
    operation: str,
    key: str | None,
    handler: Callable[[CommandContext], CommandResult],
    *,
    vessel_id: UUID | None = None,
    fields: VesselFields | None = None,
    if_match: str | None = None,
) -> VesselReceipt:
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=key,
            precondition=if_match,
            path={} if vessel_id is None else {"vessel_id": str(vessel_id)},
            body={} if fields is None else command_body(fields),
        ),
        handler=handler,
        minimum_role="scientist",
        capability=None,
        check_visibility=lambda: (
            vessels.visible_vessel(db, active_workspace(actor).id, vessel_id)
            if vessel_id is not None
            else None
        ),
    )
    return versioned_command_response(response, outcome, VesselReceipt, VesselResult)


@router.get("/vessels", responses=validation_responses(coded_refusal("invalid_cursor")))
@limiter.limit(DATA_LIMIT)
def list_vessels(
    request: Request,
    response: Response,
    actor: _Viewer,
    db: _Db,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> VesselPage:
    """List equipment in the active workspace."""
    response.headers.update(NO_STORE)
    return vessels.list_vessels(db, active_workspace(actor).id, limit, cursor)


@router.get("/vessels/{vessel_id}")
@limiter.limit(DATA_LIMIT)
def read_vessel(
    request: Request,
    response: Response,
    vessel_id: UUID,
    actor: _Viewer,
    db: _ScientificDb,
) -> VesselRead:
    """Read a vessel with its editable record ETag."""
    row = vessels.visible_vessel(db, active_workspace(actor).id, vessel_id)
    response.headers.update(NO_STORE)
    response.headers["ETag"] = versioned_etag("vessel", row.id, row.record_revision)
    return VesselRead.model_validate(row, from_attributes=True)


@router.post("/vessels", status_code=201)
@limiter.limit(WRITE_LIMIT)
def create_vessel(
    request: Request,
    response: Response,
    fields: VesselFields,
    key: Annotated[str, Depends(require_idempotency_key)],
    actor: _Scientist,
    db: _Db,
) -> VesselReceipt:
    """Create a vessel owned by the active workspace."""
    return _write(
        request,
        response,
        actor,
        db,
        "vessels.create",
        key,
        lambda ctx: vessels.create_vessel(db, ctx, fields),
        fields=fields,
    )


@router.put("/vessels/{vessel_id}", responses=_PRECONDITIONS)
@limiter.limit(WRITE_LIMIT)
def update_vessel(
    request: Request,
    response: Response,
    vessel_id: UUID,
    fields: VesselFields,
    key: _OptionalKey,
    actor: _Scientist,
    db: _Db,
    if_match: Annotated[str | None, Header()] = None,
) -> VesselReceipt:
    """Replace a vessel at its current record revision."""
    return _write(
        request,
        response,
        actor,
        db,
        "vessels.update",
        key,
        lambda ctx: vessels.update_vessel(db, ctx, vessel_id, fields),
        vessel_id=vessel_id,
        if_match=if_match,
        fields=fields,
    )


@router.delete(
    "/vessels/{vessel_id}",
    responses={
        **_PRECONDITIONS,
        **refusal_responses(
            409, "A run still names the vessel", coded_refusal(vessels.VESSEL_IN_USE)
        ),
    },
)
@limiter.limit(WRITE_LIMIT)
def delete_vessel(
    request: Request,
    response: Response,
    vessel_id: UUID,
    key: _OptionalKey,
    actor: _Scientist,
    db: _Db,
    if_match: Annotated[str | None, Header()] = None,
) -> VesselReceipt:
    """Delete a vessel that no run names."""
    return _write(
        request,
        response,
        actor,
        db,
        "vessels.delete",
        key,
        lambda ctx: vessels.delete_vessel(db, ctx, vessel_id),
        vessel_id=vessel_id,
        if_match=if_match,
    )


@router.put("/runs/{run_id}/vessel")
@limiter.limit(WRITE_LIMIT)
def set_run_vessel(
    request: Request,
    response: Response,
    run_id: UUID,
    assignment: RunVesselSet,
    key: _OptionalKey,
    actor: _Scientist,
    db: _Db,
) -> RunCommandReceiptRead:
    """Set or clear a run's vessel using the active workspace."""

    def visible(db: Session, workspace_id: UUID, run_id: UUID) -> None:
        visible_run(db, workspace_id, run_id)
        if assignment.vessel_id is not None:
            vessels.visible_vessel(db, workspace_id, assignment.vessel_id)

    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.vessel.set",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible,
        body=command_body(assignment, partial=True),
        handler=lambda ctx, scoped_id: vessels.set_run_vessel(db, ctx, scoped_id, assignment),
    )


@router.get("/runs/{run_id}/scale")
@limiter.limit(DATA_LIMIT)
def run_scale(
    request: Request, response: Response, run_id: UUID, actor: _Viewer, db: _ScientificDb
) -> RunScaleRead:
    response.headers.update(NO_STORE)
    run = visible_run(db, active_workspace(actor).id, run_id)
    return read_scale_window(db, actor, run)
