"""Read and declare a run's gas source and read its gas series."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, coded_validation_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import (
    active_workspace,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db, get_scientific_db
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.run_gas import (
    GAS_SOURCE_INVALID,
    GAS_SOURCE_MISSING,
    RunGasSeriesRead,
    RunGasSourceDeclare,
)
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import command_body
from app.services.run_commands import visible_run
from app.services.run_gas_series import read_gas_series
from app.services.run_gas_sources import (
    declare_gas_source_command,
    read_gas_source,
)

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get(
    "/runs/{run_id}/gas-source",
    response_model=RunGasSourceDeclare,
    responses={
        **validation_responses(
            coded_refusal(GAS_SOURCE_MISSING, message=TEXT),
            coded_refusal(GAS_SOURCE_INVALID, message=TEXT, field=TEXT),
        ),
        404: {"description": "No run in the active workspace has this id"},
    },
)
@limiter.limit(DATA_LIMIT)
def get_run_gas_source(
    request: Request,
    response: Response,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunGasSourceDeclare:
    """Return the stored gas source declaration."""
    response.headers.update(NO_STORE)
    return read_gas_source(db, active_workspace(actor).id, run_id)


@router.put(
    "/runs/{run_id}/gas-source",
    response_model=RunCommandReceiptRead,
    responses=coded_validation_responses(GAS_SOURCE_INVALID, message=TEXT, field=TEXT),
)
@limiter.limit(WRITE_LIMIT)
def declare_run_gas_source(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: RunGasSourceDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare or correct the channels and basis used to derive gas rates."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.gas_source.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_gas_source_command(
            db, context, scoped_id, declaration
        ),
    )


@router.get(
    "/runs/{run_id}/gas-series",
    response_model=RunGasSeriesRead,
    responses=validation_responses(
        coded_refusal(GAS_SOURCE_MISSING, message=TEXT),
        coded_refusal(GAS_SOURCE_INVALID, message=TEXT, field=TEXT),
    ),
)
@limiter.limit(DATA_LIMIT)
def get_run_gas_series(
    request: Request,
    response: Response,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> RunGasSeriesRead:
    """Return gas rates, cumulative amounts and reported controller values."""
    response.headers.update(NO_STORE)
    return read_gas_series(db, actor, run_id)
