from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import BodyLimit, no_store_route, run_command
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    parse_id_or_not_found,
    require_idempotency_key,
    require_workspace_scientist,
)
from app.core.digests import sha256_hex
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.event_import import EventConfirmation, EventFile, EventPreview
from app.schemas.runs import RunCommandReceiptRead
from app.services.event_import import apply_events, preview_events
from app.services.run_commands import visible_run

router = APIRouter(
    route_class=no_store_route(
        "event_request_invalid", max_body=BodyLimit(16 * 1024 * 1024, "event_file_too_large")
    ),
    responses={
        **validation_responses(coded_refusal("event_file_invalid", message=TEXT)),
        **refusal_responses(413, "Event file too large", coded_refusal("event_file_too_large")),
    },
)


@router.post("/runs/{run_id}/event-import/preview")
@limiter.limit(DATA_LIMIT)
def preview_event_file(
    request: Request,
    run_id: str,
    file: EventFile,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> EventPreview:
    """Inspect headers or preview the mapped rows without changing any runs."""
    workspace = active_workspace(actor).id
    run = visible_run(db, workspace, parse_id_or_not_found(run_id))
    return preview_events(db, workspace, run.id, file)


@router.post(
    "/runs/{run_id}/event-import",
    responses=refusal_responses(
        409, "Preview changed", coded_refusal("event_preview_changed", message=TEXT)
    ),
)
@limiter.limit(WRITE_LIMIT)
def confirm_event_file(
    request: Request,
    response: Response,
    run_id: str,
    file: EventConfirmation,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Apply the confirmed preview atomically across its runs."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.event.import",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body={
            **file.model_dump(mode="json", exclude={"content"}),
            "sha256": sha256_hex(file.content),
        },
        handler=lambda context, scoped_id: apply_events(db, context, scoped_id, file),
    )
