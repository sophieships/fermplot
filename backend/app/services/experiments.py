"""Workspace study authoring with retained receipts and immutable change evidence."""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.clock import transaction_now
from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.core.experiment_status import ExperimentStatus
from app.kernel.refusals import (
    BatchRefusal,
    PreconditionFailedError,
    PreconditionRequiredError,
    Refusal,
    RefusalKind,
)
from app.kernel.wire import NO_STORE, versioned_etag
from app.models.domain import (
    AuditAction,
    Experiment,
    ExperimentChange,
    TargetType,
    User,
    WorkspaceMembership,
    experiment_editable,
)
from app.schemas.auth import Principal
from app.services.audit import stage_required_audit
from app.services.command_receipts import (
    CommandContext,
    CommandResult,
    ExperimentResultReference,
    advisory_lock_key,
)
from app.services.command_transactions import CommandBusyError


def visible_experiment(
    db: Session, workspace_id: UUID, experiment_id: UUID, *, lock: bool = False
) -> Experiment:
    """Load a visible experiment, optionally protecting its authored revision."""
    query = (
        db.query(Experiment)
        .filter(Experiment.workspace_id == workspace_id, Experiment.id == experiment_id)
        .populate_existing()
    )
    if lock:
        query = query.with_for_update()
    experiment = query.first()
    if experiment is None:
        raise workspace_not_found()
    return experiment


def check_references(
    db: Session, workspace_id: UUID, fields: Mapping[str, object], *, assigning: bool = False
) -> None:
    """Hide unknown references and require active human ownership on assignment."""
    if fields.get("predecessor_id") is not None:
        visible_experiment(db, workspace_id, UUID(str(fields["predecessor_id"])))
    if fields.get("owner_membership_id") is not None:
        query = (
            db.query(WorkspaceMembership)
            .filter(
                WorkspaceMembership.id == fields["owner_membership_id"],
                WorkspaceMembership.workspace_id == workspace_id,
            )
            .populate_existing()
        )
        membership = query.first()
        if membership is None:
            raise workspace_not_found()
        if assigning:
            user = None
            if membership.user_id is not None:
                user = (
                    db.query(User)
                    .filter(User.id == membership.user_id)
                    .populate_existing()
                    .with_for_update(read=True)
                    .first()
                )
            membership = query.with_for_update(read=True).first()
            if membership is None:
                raise workspace_not_found()
            if (
                not membership.is_active
                or membership.user_id is None
                or user is None
                or not user.is_active
                or membership.user_id != user.id
            ):
                raise Refusal(
                    RefusalKind.INVALID,
                    "owner_membership_unavailable",
                    message="The owner must have an active membership in this workspace.",
                )


def record_experiment_change(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    before: Mapping[str, object] | None,
    after: Mapping[str, object],
    *,
    change_id: UUID | None = None,
    reason: str | None = None,
) -> None:
    """Stage bounded immutable evidence and its required compact audit event."""
    payload = {
        "operation": context.request.operation,
        "before": before,
        "after": after,
        "record_revision": str(experiment.record_revision),
        "context_revision": str(experiment.context_revision),
    }
    if reason is not None:
        payload["reason"] = reason
    digest = canonical_digest(payload, ASCII_COMPACT_STR)
    change_id = change_id or uuid4()
    if len(json.dumps(payload, default=str).encode()) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail={"code": "context_snapshot_too_large"})
    audit_id = stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE if before is None else AuditAction.UPDATE,
        target_type=TargetType.EXPERIMENT,
        target_id=str(experiment.id),
        before=None if before is None else {"record_revision": str(experiment.record_revision - 1)},
        after={
            "change_id": str(change_id),
            "digest": digest,
            "record_revision": str(experiment.record_revision),
            "changed_fields": sorted(after),
        },
        workspace_id=context.workspace_id,
    )
    db.add(
        ExperimentChange(
            id=change_id,
            workspace_id=context.workspace_id,
            experiment_id=experiment.id,
            operation=context.request.operation,
            reason=reason,
            actor_name=context.audit.actor_name,
            actor_principal_id=context.actor.id,
            request_id=context.audit.request_id,
            receipt_id=context.receipt_id,
            before_snapshot=before,
            after_snapshot=after,
            record_revision=experiment.record_revision,
            context_revision=experiment.context_revision,
            digest=digest,
            audit_log_id=audit_id,
        )
    )
    db.flush()


def experiment_command_result(experiment: Experiment, *, status_code: int = 200) -> CommandResult:
    """Return the successful command result carrying the experiment's current revisions."""
    reference = ExperimentResultReference(
        experiment.id, experiment.record_revision, experiment.context_revision
    )
    return CommandResult(
        status_code,
        "experiment",
        reference.experiment_id,
        reference.record_revision,
        reference.context_revision,
        reference.experiment_id,
        experiments=(reference,),
    )


def publish_experiment_change(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    before: Mapping[str, object],
    after: Mapping[str, object],
    *,
    change_id: UUID | None = None,
    reason: str | None = None,
    context_changed: bool = True,
) -> CommandResult:
    """Bump the revisions and record a non-empty change, then return the command result."""
    if after:
        experiment.record_revision += 1
        if context_changed:
            experiment.context_revision += 1
        db.flush()
        record_experiment_change(
            db, context, experiment, before, after, change_id=change_id, reason=reason
        )
    return experiment_command_result(experiment)


def _delegated_draft_owner(db: Session, context: CommandContext, fields: dict[str, Any]) -> str:
    """Return the credential holder's membership, the only owner a delegated draft takes.

    Raises:
        Refusal: 403 ``delegated_study_owner_fixed`` when the body names an owner.
    """
    if fields.get("owner_membership_id") is not None:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_study_owner_fixed", headers=NO_STORE)
    holder = (
        db.query(WorkspaceMembership.id)
        .filter(
            WorkspaceMembership.workspace_id == context.workspace_id,
            WorkspaceMembership.user_id == context.actor.id,
        )
        .scalar()
    )
    if holder is None:
        raise workspace_not_found()
    return str(holder)


def authored_experiment_timestamp(
    db: Session, field: str, supplied: str, *, started_at: datetime | None = None
) -> datetime:
    """Read an authored lifecycle date within the study and transaction bounds."""
    timestamp = datetime.fromisoformat(supplied)
    if timestamp > transaction_now(db):
        code = "datetime_future"
    elif started_at is not None and timestamp < started_at:
        code = "completion_before_start"
    else:
        return timestamp
    raise BatchRefusal(
        "design_validation_failed", [{"pointer": f"/{field}", "code": code}], error_total=1
    )


def create_experiment(db: Session, context: CommandContext) -> CommandResult:
    """Stage a planned experiment and its initial authored evidence."""
    fields = dict(context.request.body)
    if context.actor.delegated is not None:
        fields["owner_membership_id"] = _delegated_draft_owner(db, context, fields)
    check_references(db, context.workspace_id, fields, assigning=True)
    experiment = Experiment(
        id=uuid4(),
        workspace_id=context.workspace_id,
        status=ExperimentStatus.PLANNED,
        record_revision=1,
        context_revision=1,
        **fields,
    )
    db.add(experiment)
    db.flush()
    record_experiment_change(db, context, experiment, None, fields)
    return experiment_command_result(experiment, status_code=201)


def update_experiment(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Apply one metadata edit after replay, visibility and version checks."""
    fields = {
        key: value
        for key, value in context.request.body.items()
        if key not in {"change_reason", "change_reason_note"}
    }
    initial = visible_experiment(db, context.workspace_id, experiment_id)
    predecessor_requested = "predecessor_id" in fields
    predecessor = fields.get("predecessor_id")
    initial_predecessor = str(initial.predecessor_id) if initial.predecessor_id else None
    relationship_locked = predecessor_requested and predecessor != initial_predecessor
    if relationship_locked:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": advisory_lock_key("experiment-predecessors", context.workspace_id)},
        )
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    current_predecessor = str(experiment.predecessor_id) if experiment.predecessor_id else None
    if predecessor_requested and predecessor != current_predecessor and not relationship_locked:
        raise CommandBusyError("predecessor changed while locking")
    assert_experiment_editable(experiment, context.request.precondition)
    before, after = {}, {}
    for field, value in fields.items():
        current = getattr(experiment, field)
        current = str(current) if isinstance(current, UUID) else current
        if current != value:
            before[field], after[field] = current, value
    if after:
        check_references(db, context.workspace_id, after, assigning=True)
        if after.get("predecessor_id") is not None:
            if predecessor == str(experiment_id):
                raise Refusal(
                    RefusalKind.INVALID,
                    "predecessor_invalid",
                    message="An experiment cannot be its own predecessor.",
                )
            cyclic = db.execute(
                text("""
                WITH RECURSIVE ancestors AS (
                    SELECT id, predecessor_id FROM experiments
                    WHERE id = :predecessor AND workspace_id = :workspace
                    UNION
                    SELECT e.id, e.predecessor_id FROM experiments e
                    JOIN ancestors a ON e.id = a.predecessor_id
                    WHERE e.workspace_id = :workspace
                ) SELECT EXISTS(SELECT 1 FROM ancestors WHERE id = :experiment)
                """),
                {
                    "predecessor": predecessor,
                    "workspace": context.workspace_id,
                    "experiment": experiment_id,
                },
            ).scalar_one()
            if cyclic:
                raise HTTPException(status_code=409, detail={"code": "predecessor_cycle"})
        for field, value in after.items():
            setattr(experiment, field, value)
    return publish_experiment_change(db, context, experiment, before, after, context_changed=False)


def assert_experiment_revision(experiment: Experiment, precondition: str | None) -> None:
    """Require the exact current authored revision before applying a new command."""
    etag = versioned_etag("experiment", experiment.id, experiment.record_revision)
    if precondition is None:
        raise PreconditionRequiredError()
    if precondition != etag:
        raise PreconditionFailedError(current_record_revision=experiment.record_revision, etag=etag)


def experiment_state_refusal(experiment: Experiment) -> str | None:
    """Return the code refusing an edit to a study in its lifecycle state, or None."""
    if experiment_editable(experiment.status):
        return None
    return "experiment_not_editable"


def assert_experiment_state_editable(experiment: Experiment) -> None:
    """Refuse an edit to a study whose lifecycle state does not accept one."""
    code = experiment_state_refusal(experiment)
    if code is not None:
        raise HTTPException(status_code=409, detail={"code": code})


def assert_delegated_draft(experiment: Experiment, actor: Principal) -> None:
    """Refuse a delegated credential any write to a study that is not ``planned``.

    The caller holds the study row ``FOR UPDATE``, so the status read here is the one the
    write commits against: a lifecycle move either committed before the lock was granted
    and is seen, or waits for this command to finish.

    Raises:
        Refusal: 403 ``delegated_study_not_planned``.
    """
    if actor.delegated is not None and experiment.status != ExperimentStatus.PLANNED:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_study_not_planned", headers=NO_STORE)


def assert_experiment_editable(experiment: Experiment, precondition: str | None) -> None:
    """Require the current authored revision and an editable lifecycle state."""
    assert_experiment_revision(experiment, precondition)
    assert_experiment_state_editable(experiment)
