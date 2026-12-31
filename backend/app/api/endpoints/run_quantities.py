from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import admitted_preparation, get_scientific_db
from app.api.command_routes import BodyLimit, no_store_route, run_command
from app.auth import (
    active_workspace,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.response_preview import PREVIEW_REQUEST_BYTES
from app.schemas.run_quantities import (
    QuantityCommand,
    QuantityInputs,
    QuantityPreview,
    QuantityRead,
    QuantityReadings,
)
from app.schemas.runs import RunCommandReceiptRead
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.command_receipts import command_body
from app.services.quantity_inputs import quantity_inputs
from app.services.quantity_readings import read_quantity_observations
from app.services.run_commands import visible_run
from app.services.run_quantities import preview_quantity, read_quantities, write_quantity

router = APIRouter(
    route_class=no_store_route(
        "invalid_run_quantity",
        max_body=BodyLimit(PREVIEW_REQUEST_BYTES, "quantity_request_too_large"),
    )
)


@router.get(
    "/runs/{run_id}/quantities",
    response_model=list[QuantityRead],
    operation_id="list_run_quantities",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_quantities(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> list[QuantityRead]:
    return read_quantities(db, active_workspace(actor).id, run_id)


@router.post(
    "/runs/{run_id}/quantities/preview",
    response_model=QuantityPreview,
    operation_id="preview_run_quantity",
    dependencies=[Depends(require_workspace_scientist), Depends(admitted_preparation)],
)
@limiter.limit(DATA_LIMIT)
def preview_run_quantity(
    request: Request,
    run_id: UUID,
    spec: ScientificSpecV1,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> QuantityPreview:
    return preview_quantity(db, active_workspace(actor).id, run_id, spec)


@router.post(
    "/runs/{run_id}/quantities",
    response_model=RunCommandReceiptRead,
    operation_id="write_run_quantity",
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def write_run_quantity(
    request: Request,
    response: Response,
    run_id: UUID,
    body: QuantityCommand,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.quantity.write",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(body),
        handler=lambda context, scoped_id: write_quantity(db, context, scoped_id, body),
    )


@router.get(
    "/runs/{run_id}/quantities/inputs",
    response_model=QuantityInputs,
    operation_id="run_quantity_inputs",
    dependencies=[Depends(require_workspace_scientist), Depends(admitted_preparation)],
)
@limiter.limit(DATA_LIMIT)
def get_quantity_inputs(
    request: Request,
    run_id: UUID,
    include_suspect: bool = False,
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> QuantityInputs:
    return quantity_inputs(db, actor, run_id, include_suspect)


@router.get(
    "/runs/{run_id}/quantities/readings",
    response_model=QuantityReadings,
    operation_id="run_quantity_readings",
    dependencies=[Depends(require_workspace_viewer), Depends(admitted_preparation)],
)
@limiter.limit(DATA_LIMIT)
def get_quantity_readings(
    request: Request,
    run_id: UUID,
    analysis_id: UUID,
    offset: int = Query(0, ge=0, le=25000000),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> QuantityReadings:
    return read_quantity_observations(db, active_workspace(actor).id, run_id, analysis_id, offset)
