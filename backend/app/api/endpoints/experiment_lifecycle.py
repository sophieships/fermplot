"""Scoped lifecycle commands and immutable completion milestone discovery."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.api.admission import PreparationSlot, deferred_preparation_slot, get_scientific_db
from app.api.command_routes import batch_validation_route, run_prepared_command
from app.api.experiment_commands import (
    experiment_command_response,
    experiment_read_headers,
    experiment_receipt_response,
)
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    get_authorization_context,
    optional_idempotency_key,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_viewer,
    workspace_not_found,
)
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import ExperimentCompletionScalarPin, ExperimentCompletionSnapshot
from app.models.effects_captures import ExperimentCompletionEffectsPin, ExperimentEffectsCapture
from app.schemas.auth import Principal
from app.schemas.experiment_lifecycle import (
    CompletionPreparedManifest,
    CompletionScalarPinPage,
    CompletionScalarPinRead,
    CompletionSnapshotDetail,
    CompletionSnapshotList,
    CompletionSnapshotRead,
    ExperimentTransition,
    read_completion_manifest,
)
from app.schemas.experiments import CommandReceiptRead
from app.schemas.study_effects import EffectsCaptureRead
from app.services.command_receipts import CommandRequest
from app.services.effects.retained import effects_capture_read
from app.services.experiment_lifecycle import (
    ADMIN_TRANSITIONS,
    prepare_completion_effects,
    transition_experiment,
)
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
    responses={
        **validation_responses(
            coded_refusal("restore_state_required", message=TEXT),
            coded_refusal("restore_state_conflict", message=TEXT),
        ),
        **refusal_responses(
            409,
            "Lifecycle conflict, busy command, or changed Effects inputs",
            coded_refusal("inputs_changed"),
        ),
    },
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
    slot: PreparationSlot = Depends(deferred_preparation_slot),
) -> CommandReceiptRead:
    """Apply an explicit role-appropriate lifecycle command at the expected revision."""
    command = CommandRequest(
        operation=f"experiment.{body.action}",
        idempotency_key=key,
        path={"experiment_id": str(experiment_id)},
        body=body.model_dump(mode="json"),
        precondition=if_match,
    )
    if body.action == "complete":
        outcome = run_prepared_command(
            request,
            db,
            actor,
            command,
            slot,
            prepare=lambda: prepare_completion_effects(
                db.get_bind(), actor, experiment_id, command, admit=slot.acquire
            ),
            handler=lambda context, prepared: transition_experiment(
                db, context, experiment_id, prepared
            ),
            check_visibility=lambda: visible_experiment(
                db, active_workspace(actor).id, experiment_id
            ),
            minimum_role="scientist",
            capability=None,
        )
        return experiment_receipt_response(response, outcome)
    return experiment_command_response(
        request,
        response,
        db,
        actor,
        command,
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
    db: Session = Depends(get_scientific_db, scope="function"),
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
    db: Session = Depends(get_scientific_db, scope="function"),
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
    pin_rows = (
        pins.order_by(
            ExperimentCompletionScalarPin.run_id, ExperimentCompletionScalarPin.response_id
        )
        .offset(pin_offset)
        .limit(pin_limit)
        .all()
    )
    manifest = read_completion_manifest(row.response_manifest)
    captures = {}
    if isinstance(manifest, CompletionPreparedManifest):
        pin = ExperimentCompletionEffectsPin
        capture = ExperimentEffectsCapture
        captures = {
            item.id: effects_capture_read(item)
            for item in db.scalars(
                select(capture)
                .join(pin)
                .where(
                    pin.workspace_id == workspace_id,
                    pin.experiment_id == experiment_id,
                    pin.snapshot_id == snapshot_id,
                )
            )
        }
    return CompletionSnapshotDetail(
        **_snapshot_read(row).model_dump(),
        context=row.context_snapshot,
        response_manifest=manifest,
        effects_captures=[
            captures[item.capture_id] for item in manifest.effects if item.capture_id is not None
        ]
        if isinstance(manifest, CompletionPreparedManifest)
        else [],
        scalar_pins=CompletionScalarPinPage(
            pins=[CompletionScalarPinRead.model_validate(pin) for pin in pin_rows],
            total=pin_total,
            limit=pin_limit,
            offset=pin_offset,
        ),
    )


@router.get(
    "/experiments/{experiment_id}/effects/captures/{capture_id}",
    operation_id="get_experiment_effects_capture",
    responses=refusal_responses(
        404, "The capture is outside the study scope", coded_refusal("not_found")
    ),
)
@limiter.limit(DATA_LIMIT)
def get_effects_capture(
    request: Request,
    response: Response,
    experiment_id: UUID,
    capture_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> EffectsCaptureRead:
    """Read a retained Effects outcome under its experiment's workspace."""
    workspace_id = experiment_read_headers(db, actor, experiment_id, response)
    capture = ExperimentEffectsCapture
    row = db.scalar(
        select(capture).where(
            capture.workspace_id == workspace_id,
            capture.experiment_id == experiment_id,
            capture.id == capture_id,
        )
    )
    if row is None:
        raise workspace_not_found()
    return effects_capture_read(row)
