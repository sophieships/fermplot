"""Read and declare zero opening amounts on runs and experiments."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.experiment_commands import experiment_command_response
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
from app.schemas.experiments import CommandReceiptRead
from app.schemas.run_opening_amounts import RunOpeningAmountDeclare, RunOpeningAmountRead
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import CommandRequest, command_body
from app.services.run_commands import visible_run
from app.services.run_opening_amounts import (
    OPENING_AMOUNT_RUN_ARCHIVED,
    OPENING_AMOUNT_SPECIES_UNKNOWN,
    declare_experiment_opening_amount,
    declare_run_opening_amount,
    read_opening_amounts,
)

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND = refusal_responses(404, "No visible target", coded_refusal("not_found"))
_INVALID = coded_validation_responses(OPENING_AMOUNT_SPECIES_UNKNOWN, species=TEXT)
_ARCHIVED = coded_refusal(OPENING_AMOUNT_RUN_ARCHIVED, run_id=TEXT)


@router.get(
    "/runs/{run_id}/opening-amounts",
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_opening_amounts(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> list[RunOpeningAmountRead]:
    """Return the current zero declarations for the run."""
    return read_opening_amounts(db, active_workspace(actor).id, run_id)


@router.put(
    "/runs/{run_id}/opening-amounts",
    responses={**_NOT_FOUND, **_INVALID, **refusal_responses(409, "Archived run", _ARCHIVED)},
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def put_run_opening_amount(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: RunOpeningAmountDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare a species' opening amount zero on this run."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.opening_amount.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_run_opening_amount(
            db, context, scoped_id, declaration
        ),
    )


@router.put(
    "/experiments/{experiment_id}/opening-amounts",
    responses={
        **_NOT_FOUND,
        **_INVALID,
        **refusal_responses(409, "A target run is archived", _ARCHIVED),
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def put_experiment_opening_amount(
    request: Request,
    response: Response,
    experiment_id: UUID,
    declaration: RunOpeningAmountDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Declare the same zero for each of the experiment's runs, atomically."""
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.opening_amount.declare",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=command_body(declaration),
        ),
        experiment_id,
        handler=lambda context: declare_experiment_opening_amount(
            db, context, experiment_id, declaration
        ),
        capability=None,
    )
