"""Review and publish changes to imported files."""

from contextlib import nullcontext
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.source_change_commands import publish_change, stage_change
from app.api.version_input import Promotion, promote_version
from app.auth import (
    active_workspace,
    require_auth,
    require_idempotency_key,
    require_workspace_scientist,
)
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.runs import RunCommandReceiptRead
from app.schemas.source_changes import ConfirmSourceChange, SourceChange, SourceReview
from app.services.audit_context import AuditContext
from app.services.clock_alignment import visible_data_source
from app.services.command_transactions import command_budget

router = APIRouter(
    dependencies=[Depends(require_auth), Depends(require_workspace_scientist)],
    responses={
        404: {"description": "File or run not found"},
        409: {"description": "File or run changed, busy or unavailable"},
    },
)
_PATH = "/data-sources/{data_source_id}/change"


@router.post(_PATH + "/preview")
@limiter.limit(WRITE_LIMIT)
def preview_source_change(
    request: Request,
    data_source_id: UUID,
    change: SourceChange,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> SourceReview:
    """Rehearse the exact change and roll it back before returning its impact."""
    with command_budget(db, "data_source.change.preview"):
        savepoint = db.begin_nested()
        try:
            return stage_change(
                db,
                active_workspace(actor).id,
                data_source_id,
                change,
                AuditContext.from_request(request, actor),
            )[1]
        finally:
            savepoint.rollback()


@router.post(_PATH)
@limiter.limit(WRITE_LIMIT)
def confirm_source_change(
    request: Request,
    response: Response,
    data_source_id: UUID,
    change: ConfirmSourceChange,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    promotions: list[Promotion] = []
    with (
        promote_version(db, promotions)
        if change.action in ("replace", "keep_both")
        else nullcontext()
    ):
        return run_command(
            request,
            response,
            db,
            actor,
            key,
            operation="data_source.change",
            target=("data_source_id", data_source_id),
            minimum_role="scientist",
            visible=visible_data_source,
            body=change.model_dump(mode="json"),
            handler=lambda context, source_id: publish_change(
                db, context, source_id, change, promotions
            ),
        )
