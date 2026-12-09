"""A run's declared working-volume source: reading, declaring and removing it."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, coded_validation_responses, refusal_responses
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.run_volumes import RunVolumeSourceDeclare, RunVolumeSourceResponse
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import command_body
from app.services.run_commands import visible_run
from app.services.run_volume_sources import (
    VOLUME_SOURCE_INVALID,
    declare_volume_source,
    read_volume_source,
    remove_volume_source,
)

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No run in the active workspace has this id"}
}
_STALE_REVISION = refusal_responses(
    412,
    "If-Match names an earlier run data revision",
    coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
)


@router.get(
    "/runs/{run_id}/volume-source",
    response_model=RunVolumeSourceResponse,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_volume_source(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunVolumeSourceResponse:
    """Return the run's declared working-volume source, null when it declares none."""
    return read_volume_source(db, active_workspace(actor).id, run_id)


@router.put(
    "/runs/{run_id}/volume-source",
    response_model=RunCommandReceiptRead,
    responses={
        **coded_validation_responses(VOLUME_SOURCE_INVALID, message=TEXT, field=TEXT),
        **_NOT_FOUND,
        **_STALE_REVISION,
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def declare_run_volume_source(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: RunVolumeSourceDeclare,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare where the run's working volume comes from, replacing its declaration."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.volume_source.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        precondition=if_match,
        handler=lambda context, scoped_id: declare_volume_source(
            db, context, scoped_id, declaration
        ),
    )


@router.delete(
    "/runs/{run_id}/volume-source",
    response_model=RunCommandReceiptRead,
    responses={**_NOT_FOUND, **_STALE_REVISION},
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remove_run_volume_source(
    request: Request,
    response: Response,
    run_id: UUID,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Remove the run's declared working-volume source, so the run has no volume."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.volume_source.remove",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        precondition=if_match,
        handler=lambda context, scoped_id: remove_volume_source(db, context, scoped_id),
    )
