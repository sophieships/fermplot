"""Explicit study transitions with immutable completion context and retained history."""

import hashlib
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.domain import ExperimentCompletionSnapshot
from app.services.command_receipts import CommandContext, CommandResult
from app.services.completion_responses import completion_scalar_pins, freeze_completion_responses
from app.services.experiment_context import (
    MANIFEST_BYTES,
    capture_experiment_context,
    encoded_context,
)
from app.services.experiments import (
    assert_experiment_revision,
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


def transition_experiment(
    db: Session, context: CommandContext, experiment_id: UUID
) -> CommandResult:
    """Publish one lifecycle edit and any immutable completion evidence atomically."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_revision(experiment, context.request.precondition)
    body = context.request.body
    action = body["action"]
    if experiment.status not in _SOURCE_STATES[action]:
        raise HTTPException(409, detail={"code": "experiment_transition_conflict"})
    before = {"status": experiment.status}
    after = {}
    now = datetime.now(timezone.utc)
    change_id = uuid4()
    if action == "complete":
        experiment.status = "completed"
        before["completed_at"] = (
            experiment.completed_at.isoformat() if experiment.completed_at else None
        )
        experiment.completed_at = now
        after["completed_at"] = now.isoformat()
    elif action == "start":
        experiment.status = "active"
        if experiment.started_at is None:
            before["started_at"] = None
            experiment.started_at = now
            after["started_at"] = now.isoformat()
    elif action == "reopen":
        experiment.status = "active"
    elif action == "archive":
        before["archived_at"] = (
            experiment.archived_at.isoformat() if experiment.archived_at else None
        )
        before["archived_from_status"] = experiment.archived_from_status
        experiment.archived_from_status = experiment.status
        experiment.archived_at = now
        experiment.status = "archived"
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
    experiment.record_revision += 1
    after["status"] = experiment.status
    if action == "complete":
        db.flush()
        frozen_context = capture_experiment_context(db, experiment)
        prepared_manifest = freeze_completion_responses(db, experiment, frozen_context, body)
        manifest = prepared_manifest.model_dump(mode="json")
        encoded_context(manifest, maximum=MANIFEST_BYTES)
        snapshot_id = uuid4()
        digest = hashlib.sha256(
            encoded_context(
                {
                    "conclusion": body["conclusion"],
                    "reason": body["reason"],
                    "context": frozen_context,
                    "response_manifest": manifest,
                },
                maximum=MANIFEST_BYTES + 8 * 1024 * 1024,
            )
        ).hexdigest()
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
        after.update(completion_snapshot_id=str(snapshot_id), completion_digest=digest)
    record_experiment_change(
        db, context, experiment, before, after, change_id=change_id, reason=body.get("reason")
    )
    return CommandResult(
        200,
        "experiment",
        experiment.id,
        experiment.record_revision,
        experiment.context_revision,
        experiment.id,
    )
