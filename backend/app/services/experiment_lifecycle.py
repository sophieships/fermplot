"""Explicit study transitions with immutable completion context and retained history."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.study_limits import CONTEXT_BYTES, MANIFEST_BYTES
from app.models.domain import Experiment, ExperimentCompletionSnapshot, ExperimentStatus
from app.services.command_receipts import CommandContext, CommandResult
from app.services.completion_responses import completion_scalar_pins, freeze_completion_responses
from app.services.experiment_context import capture_experiment_context, encoded_context
from app.services.experiments import (
    assert_experiment_revision,
    experiment_command_result,
    record_experiment_change,
    visible_experiment,
)

ADMIN_TRANSITIONS = frozenset({"archive", "restore", "classify_legacy"})
_SOURCE_STATES = {
    "start": {"planned"},
    "complete": {"active"},
    "reopen": {"completed"},
    "archive": {"planned", "active", "completed"},
    "restore": {"archived"},
    "classify_legacy": {"legacy"},
}


def transition_allowed(experiment: Experiment, action: str) -> bool:
    """Whether the transition table lists this action from the study's current state."""
    return experiment.status in _SOURCE_STATES[action]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def apply_transition(experiment: Experiment, body: dict, now: datetime) -> tuple[dict, dict]:
    """Move a study by one table-listed action and return the fields before and after it."""
    action = body["action"]
    if not transition_allowed(experiment, action):
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})
    before = {"status": experiment.status}
    after = {}
    if action == "start":
        experiment.status = ExperimentStatus.ACTIVE
        if experiment.started_at is None:
            before["started_at"] = None
            experiment.started_at = now
            after["started_at"] = now.isoformat()
    elif action == "reopen":
        experiment.status = ExperimentStatus.ACTIVE
    elif action == "archive":
        before.update(
            archived_at=_iso(experiment.archived_at),
            archived_from_status=experiment.archived_from_status,
        )
        experiment.archived_from_status = experiment.status
        experiment.archived_at = now
        experiment.status = ExperimentStatus.ARCHIVED
        after.update(
            archived_at=now.isoformat(), archived_from_status=experiment.archived_from_status
        )
    elif action == "restore":
        target = experiment.archived_from_status
        if target is None:
            target = body.get("restore_as")
            if target is None:
                raise HTTPException(422, detail={"code": "restore_state_required"})
        elif body.get("restore_as") is not None and body["restore_as"] != target:
            raise HTTPException(422, detail={"code": "restore_state_conflict"})
        before["archived_from_status"] = experiment.archived_from_status
        experiment.status = target
        experiment.archived_from_status = None
        after["archived_from_status"] = None
    elif action == "classify_legacy":
        before["legacy_status"] = experiment.legacy_status
        experiment.status = body["target_status"]
        experiment.legacy_status = None
        after["legacy_status"] = None
        if body["archived_from_status"] is not None:
            before["archived_from_status"] = experiment.archived_from_status
            experiment.archived_from_status = body["archived_from_status"]
            after["archived_from_status"] = experiment.archived_from_status
    elif action == "complete":
        experiment.status = ExperimentStatus.COMPLETED
    if completes(body):
        before["completed_at"] = _iso(experiment.completed_at)
        experiment.completed_at = now
        after["completed_at"] = now.isoformat()
    after["status"] = experiment.status
    return before, after


def completes(body: dict) -> bool:
    """Whether a lifecycle command records a completion milestone."""
    return body["action"] == "complete" or (
        body["action"] == "classify_legacy"
        and ExperimentStatus.COMPLETED in (body["target_status"], body["archived_from_status"])
    )


def _record_completion(
    db: Session, context: CommandContext, experiment: Experiment, body: dict, change_id: UUID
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
    db.add_all(completion_scalar_pins(
        prepared_manifest, snapshot_id, experiment.id, context.workspace_id
    ))
    return {"completion_snapshot_id": str(snapshot_id), "completion_digest": digest}


def transition_experiment(
    db: Session, context: CommandContext, experiment_id: UUID
) -> CommandResult:
    """Publish one lifecycle edit and any immutable completion evidence atomically."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_revision(experiment, context.request.precondition)
    body = context.request.body
    change_id = uuid4()
    before, after = apply_transition(experiment, body, datetime.now(timezone.utc))
    experiment.record_revision += 1
    if completes(body):
        after.update(_record_completion(db, context, experiment, body, change_id))
    record_experiment_change(
        db, context, experiment, before, after, change_id=change_id, reason=body.get("reason")
    )
    return experiment_command_result(experiment)
