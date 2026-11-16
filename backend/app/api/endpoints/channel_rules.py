"""Applying a newer source profile revision's channel rules to a data source."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.channel_rules_commands import APPLY_OPERATION, apply_channel_rules
from app.api.ingestion_queue import ingestion_command
from app.api.refusals import coded_refusal, refusal_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.commands import require_idempotency_key
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.channel_rules import ChannelRulesApply
from app.schemas.ingestion import IngestionAcceptedResponse
from app.services.clock_alignment import visible_data_source
from app.services.command_receipts import CommandRequest

router = APIRouter(dependencies=[Depends(require_auth)])

_CODED: dict[str, object] = {
    "type": "object", "required": ["code"], "properties": {"code": {"type": "string"}}
}
_RESPONSES = {
    **refusal_responses(
        404,
        "No such data source or source profile revision in the active workspace",
        coded_refusal("not_found"),
    ),
    **refusal_responses(
        409,
        "The source or the revision refuses the rules, the source has active ingestion work, "
        "or the key was reused",
        _CODED,
    ),
    **validation_responses(
        coded_refusal("idempotency_key_required"), coded_refusal("idempotency_key_invalid")
    ),
}


def _visible(db: Session, workspace_id: UUID, data_source_id: UUID) -> None:
    visible_data_source(db, workspace_id, data_source_id)


@router.post(
    "/data-sources/{data_source_id}/channel-rules",
    response_model=IngestionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_RESPONSES,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def apply_data_source_channel_rules(
    request: Request,
    response: Response,
    data_source_id: UUID,
    body: ChannelRulesApply,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Pin the source to a newer approved revision of its profile and reprocess it."""
    workspace_id = active_workspace(actor).id
    return ingestion_command(
        request,
        response,
        db,
        actor,
        CommandRequest(
            APPLY_OPERATION,
            key,
            path={"data_source_id": str(data_source_id)},
            body=body.model_dump(mode="json"),
        ),
        handler=lambda context: apply_channel_rules(
            db, context, data_source_id, body.source_profile_revision_id
        ),
        check_visibility=lambda: _visible(db, workspace_id, data_source_id),
        source_of=lambda: data_source_id,
    )
