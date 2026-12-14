"""Scoped labeled reference commands and bounded reference interval reads."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.admission import get_scientific_db
from app.api.command_routes import batch_validation_route
from app.api.experiment_commands import experiment_command_response, experiment_read_headers
from app.auth import (
    active_workspace,
    get_authorization_context,
    optional_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.db.database import get_db
from app.models.domain import ExperimentReferenceRun, Run
from app.schemas.auth import Principal
from app.schemas.experiment_references import (
    ReferenceRunAdd,
    ReferenceRunList,
    ReferenceRunRead,
    ReferenceRunRemove,
)
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest
from app.services.experiment_references import check_reference_visibility, edit_reference

router = APIRouter(route_class=batch_validation_route())


def _add_visibility(
    experiment_id: UUID,
    body: ReferenceRunAdd,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_reference_visibility(db, active_workspace(actor).id, experiment_id, body.run_id)


def _remove_visibility(
    experiment_id: UUID,
    run_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_reference_visibility(db, active_workspace(actor).id, experiment_id, run_id)


@router.post(
    "/experiments/{experiment_id}/reference-runs",
    response_model=CommandReceiptRead,
    operation_id="add_experiment_reference_run",
    dependencies=[Depends(_add_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_reference(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ReferenceRunAdd,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Add an explicitly labeled reference without changing its home or conditions."""
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.references.add",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=body.model_dump(mode="json"),
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: edit_reference(
            db, context, experiment_id, body.run_id, remove=False
        ),
        design_visibility=lambda: check_reference_visibility(
            db, active_workspace(actor).id, experiment_id, body.run_id
        ),
    )


@router.post(
    "/experiments/{experiment_id}/reference-runs/{run_id}/remove",
    response_model=CommandReceiptRead,
    operation_id="remove_experiment_reference_run",
    dependencies=[Depends(_remove_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def remove_reference(
    request: Request,
    response: Response,
    experiment_id: UUID,
    run_id: UUID,
    body: ReferenceRunRemove | None = None,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Close a reference interval while retaining its original label and provenance."""
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.references.remove",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id), "run_id": str(run_id)},
            body={},
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: edit_reference(db, context, experiment_id, run_id, remove=True),
        design_visibility=lambda: check_reference_visibility(
            db, active_workspace(actor).id, experiment_id, run_id
        ),
    )


@router.get(
    "/experiments/{experiment_id}/reference-runs",
    response_model=ReferenceRunList,
    operation_id="list_experiment_reference_runs",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_references(
    request: Request,
    response: Response,
    experiment_id: UUID,
    include_removed: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ReferenceRunList:
    """Read labeled references with archived targets explicitly marked historical."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    query = (
        db.query(ExperimentReferenceRun, Run.name, Run.status)
        .join(
            Run,
            (Run.id == ExperimentReferenceRun.run_id)
            & (Run.workspace_id == ExperimentReferenceRun.workspace_id),
        )
        .filter(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
        )
    )
    if not include_removed:
        query = query.filter(ExperimentReferenceRun.removed_at.is_(None))
    total = query.count()
    rows = (
        query.order_by(ExperimentReferenceRun.position, ExperimentReferenceRun.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return ReferenceRunList(
        references=[
            ReferenceRunRead(
                id=row.id,
                run_id=row.run_id,
                run_name=name,
                run_status=status,
                label=row.label,
                position=row.position,
                added_at=row.added_at,
                added_change_id=row.added_change_id,
                removed_at=row.removed_at,
                removed_change_id=row.removed_change_id,
                historical=status == ARCHIVED_RUN_STATUS or row.removed_at is not None,
            )
            for row, name, status in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
