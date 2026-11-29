"""Scoped lifecycle commands and immutable completion milestone discovery."""

import json
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session, load_only
from pydantic import TypeAdapter

from app.api.command_routes import batch_validation_route
from app.api.experiment_commands import experiment_command_response, experiment_read_headers
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_viewer,
    workspace_not_found,
)
from app.core.commands import optional_idempotency_key
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, get_scientific_db
from app.models.domain import ExperimentCompletionScalarPin, ExperimentCompletionSnapshot
from app.schemas.auth import Principal
from app.schemas.experiment_lifecycle import (
    CompletionResponseManifest,
    CompletionScalarPinPage,
    CompletionScalarPinRead,
    CompletionSnapshotDetail,
    CompletionSnapshotList,
    CompletionSnapshotRead,
    ExperimentTransition,
)
from app.schemas.experiments import CommandReceiptRead
from app.services.command_receipts import CommandRequest
from app.services.experiment_lifecycle import ADMIN_TRANSITIONS, transition_experiment
from app.services.experiments import visible_experiment

router = APIRouter(route_class=batch_validation_route())


def _transition_visibility(
    experiment_id: UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    visible_experiment(db, active_workspace(actor).id, experiment_id)


def _transition_authority(
    body: ExperimentTransition, actor: Principal = Depends(require_workspace_scientist)
) -> Principal:
    if body.action in ADMIN_TRANSITIONS:
        return require_workspace_admin(actor)
    return actor


@router.post(
    "/experiments/{experiment_id}/transitions",
    response_model=CommandReceiptRead,
    operation_id="transition_experiment",
    dependencies=[Depends(_transition_visibility), Depends(_transition_authority)],
)
@limiter.limit(DATA_LIMIT)
def post_transition(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ExperimentTransition,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(_transition_authority),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Apply an explicit role-appropriate lifecycle command at the expected revision."""
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation=f"experiment.{body.action}",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=body.model_dump(mode="json"),
            precondition=if_match,
        ),
        experiment_id,
        handler=lambda context: transition_experiment(db, context, experiment_id),
        minimum_role="admin" if body.action in ADMIN_TRANSITIONS else "scientist",
    )


def _snapshot_read(row: ExperimentCompletionSnapshot) -> CompletionSnapshotRead:
    return CompletionSnapshotRead(
        id=row.id,
        experiment_id=row.experiment_id,
        record_revision=str(row.record_revision),
        context_revision=str(row.context_revision),
        conclusion=row.conclusion,
        change_id=row.change_id,
        receipt_id=row.receipt_id,
        actor=row.actor_name,
        actor_principal_id=row.actor_principal_id,
        reason=row.reason,
        digest=row.digest,
        created_at=row.created_at,
    )


@router.get(
    "/experiments/{experiment_id}/completion-snapshots",
    response_model=CompletionSnapshotList,
    operation_id="list_experiment_completion_snapshots",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_completion_snapshots(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
) -> CompletionSnapshotList:
    """Read bounded milestone metadata without hydrating completion context payloads."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    model = ExperimentCompletionSnapshot
    query = db.query(model).filter(
        model.workspace_id == workspace_id, model.experiment_id == experiment_id
    )
    total = query.count()
    columns = [
        getattr(model, name)
        for name in (
            "id",
            "experiment_id",
            "record_revision",
            "context_revision",
            "conclusion",
            "change_id",
            "receipt_id",
            "actor_name",
            "actor_principal_id",
            "reason",
            "digest",
            "created_at",
        )
    ]
    rows = (
        query.options(load_only(*columns))
        .order_by(model.record_revision.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return CompletionSnapshotList(
        snapshots=[_snapshot_read(row) for row in rows], total=total, limit=limit, offset=offset
    )


@router.get(
    "/experiments/{experiment_id}/completion-snapshots/{snapshot_id}",
    response_model=CompletionSnapshotDetail,
    operation_id="get_experiment_completion_snapshot",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_completion_snapshot(
    request: Request,
    response: Response,
    experiment_id: UUID,
    snapshot_id: UUID,
    pin_limit: int = Query(50, ge=1, le=200),
    pin_offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
) -> CompletionSnapshotDetail:
    """Read the exact retained milestone after checking its same-workspace parent."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    row = (
        db.query(ExperimentCompletionSnapshot)
        .filter(
            ExperimentCompletionSnapshot.workspace_id == workspace_id,
            ExperimentCompletionSnapshot.experiment_id == experiment_id,
            ExperimentCompletionSnapshot.id == snapshot_id,
        )
        .first()
    )
    if row is None:
        raise workspace_not_found()
    pins = db.query(ExperimentCompletionScalarPin).filter_by(
        snapshot_id=snapshot_id, experiment_id=experiment_id, workspace_id=workspace_id
    )
    pin_total = pins.count()
    pin_rows = pins.order_by(
        ExperimentCompletionScalarPin.run_id, ExperimentCompletionScalarPin.response_id
    ).offset(pin_offset).limit(pin_limit).all()
    return CompletionSnapshotDetail(
        **_snapshot_read(row).model_dump(),
        context=row.context_snapshot,
        response_manifest=TypeAdapter(CompletionResponseManifest).validate_json(
            json.dumps(row.response_manifest)
        ),
        scalar_pins=CompletionScalarPinPage(
            pins=[CompletionScalarPinRead.model_validate(pin) for pin in pin_rows],
            total=pin_total, limit=pin_limit, offset=pin_offset,
        ),
    )
