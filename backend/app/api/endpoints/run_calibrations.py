"""Read and declare a run's optical density and inline probe calibrations."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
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
from app.schemas.do_calibration import DOCalibrationDeclare, DOCalibrationRead
from app.schemas.ph_calibration import PHCalibrationDeclare, PHCalibrationRead
from app.schemas.run_calibrations import RunCalibrationDeclare, RunCalibrationsResponse
from app.schemas.runs import RunCommandReceiptRead
from app.services.command_receipts import command_body
from app.services.run_calibrations import (
    CALIBRATION_INVALID,
    declare_calibration,
    declare_do_calibration,
    declare_ph_calibration,
    do_calibration,
    read_calibrations,
    remove_calibration,
)
from app.services.run_commands import visible_run

router = APIRouter(dependencies=[Depends(require_auth)])

_NOT_FOUND: dict[int | str, dict[str, object]] = {
    404: {"description": "No run in the active workspace has this id"}
}


@router.get(
    "/runs/{run_id}/calibrations",
    response_model=RunCalibrationsResponse,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_calibrations(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> RunCalibrationsResponse:
    """Return the run's calibrations in metric code order."""
    return read_calibrations(db, active_workspace(actor).id, run_id)


@router.put(
    "/runs/{run_id}/calibrations/{metric_id}",
    response_model=RunCommandReceiptRead,
    responses={
        **coded_validation_responses(CALIBRATION_INVALID, message=TEXT, field=TEXT),
        **_NOT_FOUND,
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def declare_run_calibration(
    request: Request,
    response: Response,
    run_id: UUID,
    metric_id: UUID,
    declaration: RunCalibrationDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare or replace the run's calibration for an optical density metric."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.calibration.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"metric_id": str(metric_id)},
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_calibration(
            db, context, scoped_id, metric_id, declaration
        ),
    )


@router.delete(
    "/runs/{run_id}/calibrations/{metric_id}",
    response_model=RunCommandReceiptRead,
    responses=refusal_responses(
        404, "No visible run or no calibration for this metric", coded_refusal("not_found")
    ),
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def remove_run_calibration(
    request: Request,
    response: Response,
    run_id: UUID,
    metric_id: UUID,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Remove the run's calibration for an optical density metric."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.calibration.remove",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        path={"metric_id": str(metric_id)},
        handler=lambda context, scoped_id: remove_calibration(db, context, scoped_id, metric_id),
    )


@router.get(
    "/runs/{run_id}/ph-calibration",
    response_model=PHCalibrationRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_ph_calibration(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> PHCalibrationRead:
    """Read the run's declared inline pH buffers."""
    run = visible_run(db, active_workspace(actor).id, run_id)
    return PHCalibrationRead(buffers=run.ph_calibration_buffers)


@router.put(
    "/runs/{run_id}/ph-calibration",
    response_model=RunCommandReceiptRead,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def declare_run_ph_calibration(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: PHCalibrationDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare or replace the run's inline pH buffers."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.ph_calibration.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_ph_calibration(
            db, context, scoped_id, declaration
        ),
    )


@router.get(
    "/runs/{run_id}/do-calibration",
    response_model=DOCalibrationRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_run_do_calibration(
    request: Request,
    run_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> DOCalibrationRead:
    """Read the run's declared dissolved oxygen calibration."""
    run = visible_run(db, active_workspace(actor).id, run_id)
    return DOCalibrationRead(calibration=do_calibration(run))


@router.put(
    "/runs/{run_id}/do-calibration",
    response_model=RunCommandReceiptRead,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def declare_run_do_calibration(
    request: Request,
    response: Response,
    run_id: UUID,
    declaration: DOCalibrationDeclare,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Declare or replace the run's dissolved oxygen calibration."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="run.do_calibration.declare",
        target=("run_id", run_id),
        minimum_role="scientist",
        visible=visible_run,
        body=command_body(declaration),
        handler=lambda context, scoped_id: declare_do_calibration(
            db, context, scoped_id, declaration
        ),
    )
