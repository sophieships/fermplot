"""Guarded execution membership commands backed by retained binding intervals."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import PreparationSlot, deferred_preparation_slot
from app.api.command_routes import batch_validation_route
from app.api.experiment_commands import (
    experiment_command_response,
    experiment_receipt_response,
    run_design_command,
)
from app.auth import (
    active_workspace,
    get_authorization_context,
    optional_idempotency_key,
    require_idempotency_key,
    require_workspace_scientist,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.experiment_membership import ExecutionBindingBatch, ExecutionUnassign
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest
from app.services.experiment_membership import (
    bind_executions,
    check_binding_visibility,
    unassign_execution,
)

router = APIRouter(route_class=batch_validation_route())


def _binding_visibility(
    experiment_id: UUID,
    body: ExecutionBindingBatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_binding_visibility(
        db, active_workspace(actor).id, experiment_id, body.model_dump(mode="json")["bindings"]
    )


def _unassign_visibility(
    experiment_id: UUID,
    run_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_binding_visibility(
        db, active_workspace(actor).id, experiment_id, [{"run_id": str(run_id)}]
    )


@router.post(
    "/experiments/{experiment_id}/runs",
    response_model=CommandReceiptRead,
    operation_id="bind_experiment_runs",
    dependencies=[Depends(_binding_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_bindings(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ExecutionBindingBatch,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Bind existing runs to explicit planned slots and return one retained receipt."""
    values = body.model_dump(mode="json")
    outcome = run_design_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="experiment.runs.bind",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=values,
            precondition=if_match,
        ),
        slot,
        handler=lambda context, capture: bind_executions(db, context, experiment_id, capture),
        check_visibility=lambda: check_binding_visibility(
            db, active_workspace(actor).id, experiment_id, values["bindings"]
        ),
    )
    return experiment_receipt_response(response, outcome)


@router.post(
    "/experiments/{experiment_id}/runs/{run_id}/unassign",
    response_model=CommandReceiptRead,
    operation_id="unassign_experiment_run",
    dependencies=[Depends(_unassign_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_unassign(
    request: Request,
    response: Response,
    experiment_id: UUID,
    run_id: UUID,
    body: ExecutionUnassign,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Unassign a stopped execution without deleting its plan or scientific data."""
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.runs.unassign",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id), "run_id": str(run_id)},
            body=body.model_dump(mode="json"),
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: unassign_execution(db, context, experiment_id, run_id),
        design_visibility=lambda: check_binding_visibility(
            db, active_workspace(actor).id, experiment_id, [{"run_id": str(run_id)}]
        ),
    )
