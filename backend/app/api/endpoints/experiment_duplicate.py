"""Reasoned source-version follow-up creation with permanent command replay."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import batch_validation_route
from app.api.experiment_commands import experiment_command_response
from app.api.refusals import OWNER_MEMBERSHIP_UNAVAILABLE, validation_responses
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
)
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.experiment_duplicate import ExperimentDuplicate
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest
from app.services.experiment_duplicate import check_duplicate_visibility, duplicate_experiment

router = APIRouter(route_class=batch_validation_route())


def _duplicate_visibility(
    experiment_id: UUID,
    body: ExperimentDuplicate,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_duplicate_visibility(
        db, active_workspace(actor).id, experiment_id, body.model_dump(mode="json")
    )


@router.post(
    "/experiments/{experiment_id}/duplicate",
    response_model=CommandReceiptRead,
    operation_id="duplicate_experiment",
    responses=validation_responses(OWNER_MEMBERSHIP_UNAVAILABLE),
    status_code=201,
    dependencies=[Depends(_duplicate_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_duplicate(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ExperimentDuplicate,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Create a fresh planned follow-up from selected source planning rows."""
    values = body.model_dump(mode="json")
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.duplicate",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: duplicate_experiment(db, context, experiment_id),
        design_visibility=lambda: check_duplicate_visibility(
            db, active_workspace(actor).id, experiment_id, values
        ),
    )
