"""Multi-parent execution moves with stable grouped command receipts."""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import batch_validation_route, command_receipt, move_command_errors
from app.core.authorization import (
    active_workspace, get_authorization_context, require_workspace_scientist,
)
from app.core.commands import apply_receipt_headers, require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.experiment_moves import (
    ExecutionMoveBatch, MoveCommandReceiptRead, MoveExperimentReference, MoveResultRead,
)
from app.services.audit_context import AuditContext
from app.services.command_receipts import (
    CommandRequest,
    execute_command,
)
from app.services.experiment_moves import check_move_visibility, move_executions

router = APIRouter(route_class=batch_validation_route())


def _move_visibility(
    body: ExecutionMoveBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_move_visibility(db, active_workspace(actor).id, body.model_dump(mode="json"))


@router.post(
    "/experiments/move-runs", response_model=MoveCommandReceiptRead,
    operation_id="move_experiment_runs",
    dependencies=[Depends(_move_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_moves(
    request: Request,
    response: Response,
    body: ExecutionMoveBatch,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Move stopped executions together using the exact supplied parent revisions."""
    values = body.model_dump(mode="json")
    with move_command_errors():
        outcome = execute_command(
            db,
            capability="planning", actor=actor, audit=AuditContext.from_request(request, actor),
            minimum_role="scientist",
            request=CommandRequest(
                operation="experiment.runs.move", idempotency_key=key, path={}, body=values,
            ),
            check_visibility=lambda: check_move_visibility(db, active_workspace(actor).id, values),
            handler=lambda context: move_executions(db, context),
        )
    receipt = outcome.receipt
    apply_receipt_headers(response, receipt, replayed=outcome.replayed)
    return command_receipt(
        receipt, MoveCommandReceiptRead,
        result=MoveResultRead(id=receipt.result_id, experiments=[
            MoveExperimentReference(id=row.experiment_id, record_revision=str(row.record_revision),
                                    context_revision=str(row.context_revision))
            for row in outcome.experiments
        ]),
    )
