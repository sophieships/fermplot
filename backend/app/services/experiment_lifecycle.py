"""Explicit study transitions with immutable completion context and retained history."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.clock import transaction_time
from app.core.digests import sha256_hex
from app.core.experiment_status import (
    EXPERIMENT_ACTIONS,
    EXPERIMENT_STATUS,
    ExperimentStatusActor,
)
from app.core.state_machine import MoveRefused, transition
from app.core.study_limits import CONTEXT_BYTES, MANIFEST_BYTES
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Experiment, ExperimentCompletionSnapshot
from app.schemas.auth import Principal
from app.services.analysis_plans import ensure_analysis_plan
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.completion_responses import (
    completion_effects_pins,
    completion_preparation_matrix,
    completion_scalar_pins,
    freeze_completion_responses,
    load_completion_effects,
)
from app.services.effects.retained import PreparedEffects, prepare_effects
from app.services.experiment_context import capture_experiment_context, encoded_context
from app.services.experiment_refusals import ExperimentRefused
from app.services.experiments import (
    assert_experiment_revision,
    authored_experiment_timestamp,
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


def _assert_transition_allowed(experiment: Experiment, action: str) -> None:
    if not transition_allowed(experiment, action):
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})


def _iso(value: object) -> object:
    return value.astimezone(timezone.utc).isoformat() if isinstance(value, datetime) else value


def _target(experiment: Experiment, action: str, body: Mapping[str, object]) -> str:
    if action != "restore":
        return next(
            move.target for move in EXPERIMENT_ACTIONS[action] if move.source == experiment.status
        )
    target = experiment.archived_from_status
    if target is None:
        target = body.get("restore_as")
        if target is None:
            raise Refusal(
                RefusalKind.INVALID,
                "restore_state_required",
                message="Select a state to restore this experiment to.",
            )
    elif body.get("restore_as") is not None and body["restore_as"] != target:
        raise Refusal(
            RefusalKind.INVALID,
            "restore_state_conflict",
            message="The requested state does not match the experiment's state before archiving.",
        )
    return str(target)


def apply_transition(
    db: Session, experiment: Experiment, body: Mapping[str, object]
) -> tuple[dict[str, object], dict[str, object]]:
    """Move a study by one table-listed action and return the fields before and after it."""
    action = str(body["action"])
    _assert_transition_allowed(experiment, action)
    source = experiment.status
    target = _target(experiment, action, body)
    move = EXPERIMENT_STATUS.move(source, target)
    if move is None:
        raise MoveRefused(EXPERIMENT_STATUS, source, target)
    written = (*move.sets, *sorted(move.chosen))
    before = {"status": source, **{name: _iso(getattr(experiment, name)) for name in written}}
    values = {name: body.get(name) for name in move.chosen}
    if action in ("start", "complete"):
        field = "started_at" if action == "start" else "completed_at"
        timestamp = body.get(field)
        values[field] = (
            authored_experiment_timestamp(
                db,
                field,
                str(timestamp),
                started_at=experiment.started_at if action == "complete" else None,
            )
            if timestamp is not None
            else transaction_time()
        )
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
        values=values,
    )
    if moved is None:
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})
    after = {name: _iso(moved.after[name]) for name in written}
    return before, {**after, "status": moved.after["status"]}


def prepare_completion_effects(
    bind: Engine | Connection,
    actor: Principal,
    experiment_id: UUID,
    command: CommandRequest,
    *,
    admit: Callable[[], None],
) -> PreparedEffects | None:
    """Fit completion Effects after closing the read snapshot."""
    with scientific_read_session(bind) as snapshot:
        experiment = visible_experiment(snapshot, active_workspace(actor).id, experiment_id)
        try:
            assert_experiment_revision(experiment, command.precondition)
            _assert_transition_allowed(experiment, "complete")
            matrix = completion_preparation_matrix(snapshot, experiment, command.body)
        except (Refusal, HTTPException):
            # The locked command decides whether the completion can proceed.
            return None
        if matrix is None:
            return None
        admit()
        try:
            inputs = load_completion_effects(snapshot, experiment, matrix)
        except (Refusal, HTTPException):
            return None
        # The locked load sees the revision written by the completion itself.
        inputs = replace(
            inputs,
            study=inputs.study.model_copy(
                update={"record_revision": str(experiment.record_revision + 1)}
            ),
        )
    try:
        return prepare_effects(inputs)
    except ExperimentRefused as exc:
        return PreparedEffects(exc, inputs.digest())


def _record_completion(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    body: Mapping[str, object],
    change_id: UUID,
    prepared: PreparedEffects | None,
) -> dict[str, str]:
    db.flush()
    frozen_context = capture_experiment_context(db, experiment)
    prepared_manifest = freeze_completion_responses(db, experiment, frozen_context, body, prepared)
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
    db.add_all(
        completion_scalar_pins(
            prepared_manifest.matrix, snapshot_id, experiment.id, context.workspace_id
        )
    )
    db.add_all(completion_effects_pins(prepared_manifest, snapshot_id, experiment))
    return {"completion_snapshot_id": str(snapshot_id), "completion_digest": digest}


def transition_experiment(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    prepared: PreparedEffects | None = None,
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
        after.update(_record_completion(db, context, experiment, body, change_id, prepared))
    record_experiment_change(
        db, context, experiment, before, after, change_id=change_id, reason=body.get("reason")
    )
    return experiment_command_result(experiment)
