"""Explicit study transitions with immutable completion context and retained history."""

from collections.abc import Mapping
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.experiment_status import (
    EXPERIMENT_ACTIONS,
    EXPERIMENT_STATUS,
    ExperimentStatusActor,
)
from app.core.state_machine import MoveRefused, transition
from app.core.study_limits import CONTEXT_BYTES, MANIFEST_BYTES
from app.models.domain import Experiment, ExperimentCompletionSnapshot
from app.schemas.experiment_lifecycle import CompletionPreparedManifest
from app.services.analysis_plans import ensure_analysis_plan
from app.services.command_receipts import CommandContext, CommandResult
from app.services.completion_responses import (
    completion_effects_pins,
    completion_scalar_pins,
    freeze_completion_responses,
)
from app.services.experiment_context import capture_experiment_context, encoded_context
from app.services.experiments import (
    assert_experiment_revision,
    experiment_command_result,
    record_experiment_change,
    visible_experiment,
)

ADMIN_TRANSITIONS = frozenset(
    action
    for action, moves in EXPERIMENT_ACTIONS.items()
    if all(ExperimentStatusActor.ADMIN in move.actors for move in moves)
)


def transition_allowed(experiment: Experiment, action: str) -> bool:
    """Whether the declared lifecycle lists this action from the study's current state."""
    return any(move.source == experiment.status for move in EXPERIMENT_ACTIONS[action])


def _iso(value: object) -> object:
    return value.astimezone(timezone.utc).isoformat() if isinstance(value, datetime) else value


def _target(experiment: Experiment, action: str, body: Mapping[str, object]) -> str:
    if action == "classify_legacy":
        return str(body["target_status"])
    if action != "restore":
        return next(
            move.target for move in EXPERIMENT_ACTIONS[action] if move.source == experiment.status
        )
    target = experiment.archived_from_status
    if target is None:
        target = body.get("restore_as")
        if target is None:
            raise HTTPException(422, detail={"code": "restore_state_required"})
    elif body.get("restore_as") is not None and body["restore_as"] != target:
        raise HTTPException(422, detail={"code": "restore_state_conflict"})
    return str(target)


def apply_transition(
    db: Session, experiment: Experiment, body: Mapping[str, object]
) -> tuple[dict, dict]:
    """Move a study by one table-listed action and return the fields before and after it."""
    action = str(body["action"])
    if not transition_allowed(experiment, action):
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})
    source = experiment.status
    target = _target(experiment, action, body)
    move = EXPERIMENT_STATUS.move(source, target)
    if move is None:
        raise MoveRefused(EXPERIMENT_STATUS, source, target)
    kept = {"started_at"} if experiment.started_at is not None else set()
    written = [name for name in (*move.sets, *sorted(move.chosen)) if name not in kept]
    before = {"status": source, **{name: _iso(getattr(experiment, name)) for name in written}}
    moved = transition(
        db,
        EXPERIMENT_STATUS,
        Experiment.status,
        where=Experiment.id == experiment.id,
        source=source,
        target=target,
        actor=(
            ExperimentStatusActor.ADMIN
            if action in ADMIN_TRANSITIONS
            else ExperimentStatusActor.SCIENTIST
        ),
        values={name: body[name] for name in move.chosen},
    )
    if moved is None:
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})
    after = {name: _iso(moved.after[name]) for name in written}
    return before, {**after, "status": moved.after["status"]}


def _record_completion(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    body: Mapping[str, object],
    change_id: UUID,
) -> dict:
    db.flush()
    frozen_context = capture_experiment_context(db, experiment)
    prepared_manifest = freeze_completion_responses(db, experiment, frozen_context, body)
    manifest = prepared_manifest.model_dump(mode="json")
    encoded_context(manifest, maximum=MANIFEST_BYTES)
    snapshot_id = uuid4()
    digest = sha256_hex(
        encoded_context(
            {
                "conclusion": body["conclusion"],
                "reason": body["reason"],
                "context": frozen_context,
                "response_manifest": manifest,
            },
            maximum=MANIFEST_BYTES + CONTEXT_BYTES,
        )
    )
    db.add(
        ExperimentCompletionSnapshot(
            id=snapshot_id,
            experiment_id=experiment.id,
            workspace_id=context.workspace_id,
            record_revision=experiment.record_revision,
            context_revision=experiment.context_revision,
            conclusion=body["conclusion"],
            change_id=change_id,
            receipt_id=context.receipt_id,
            actor_name=context.audit.actor_name,
            actor_principal_id=context.actor.id,
            reason=body["reason"],
            context_snapshot=frozen_context,
            response_manifest=manifest,
            digest=digest,
        )
    )
    db.flush()
    if isinstance(prepared_manifest, CompletionPreparedManifest):
        db.add_all(
            completion_scalar_pins(
                prepared_manifest.matrix, snapshot_id, experiment.id, context.workspace_id
            )
        )
        db.add_all(completion_effects_pins(prepared_manifest, snapshot_id, experiment))
    return {"completion_snapshot_id": str(snapshot_id), "completion_digest": digest}


def transition_experiment(
    db: Session, context: CommandContext, experiment_id: UUID
) -> CommandResult:
    """Publish one lifecycle edit and any immutable completion evidence atomically."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_revision(experiment, context.request.precondition)
    body = context.request.body
    change_id = uuid4()
    before, after = apply_transition(db, experiment, body)
    experiment.record_revision += 1
    if body["action"] == "start":
        ensure_analysis_plan(db, experiment, context.request.operation, change_id=change_id)
    if body["action"] == "complete":
        after.update(_record_completion(db, context, experiment, body, change_id))
    record_experiment_change(
        db, context, experiment, before, after, change_id=change_id, reason=body.get("reason")
    )
    return experiment_command_result(experiment)
