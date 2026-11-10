"""Labeled reference intervals that preserve execution ownership and scientific data."""

from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.core.study_limits import PLANNING_LIMITS
from app.models.domain import ExperimentReferenceRun
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_membership import _visible_runs
from app.services.experiments import (
    assert_experiment_editable,
    publish_experiment_change,
    visible_experiment,
)


def check_reference_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, run_id: UUID
) -> None:
    """Resolve both visible parents before permission checks and idempotent replay."""
    visible_experiment(db, workspace_id, experiment_id)
    _visible_runs(db, workspace_id, {str(run_id)})


def edit_reference(
    db: Session, context: CommandContext, experiment_id: UUID, run_id: UUID, *, remove: bool
) -> CommandResult:
    """Add or close one reference interval without changing the referenced run's home."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_editable(experiment, context.request.precondition)
    run = _visible_runs(db, context.workspace_id, {str(run_id)}, lock=True)[str(run_id)]
    query = db.query(ExperimentReferenceRun).filter(
        ExperimentReferenceRun.workspace_id == context.workspace_id,
        ExperimentReferenceRun.experiment_id == experiment_id,
        ExperimentReferenceRun.removed_at.is_(None),
    )
    reference = query.filter(ExperimentReferenceRun.run_id == run_id).with_for_update().first()
    before, after = {}, {}
    change_id = uuid4()
    if remove:
        if reference is not None:
            before["reference"] = {
                "id": str(reference.id),
                "run_id": str(run_id),
                "label": reference.label,
                "position": reference.position,
            }
            removed_at = database_now(db)
            reference.removed_at = removed_at
            reference.removed_change_id = change_id
            after["reference"] = {
                **before["reference"],
                "removed_at": removed_at.isoformat(),
            }
    else:
        if run.experiment_id == experiment_id:
            raise HTTPException(409, detail={"code": "reference_home_overlap"})
        if reference is not None:
            if (
                reference.label != context.request.body["label"]
                or reference.position != context.request.body["position"]
            ):
                raise HTTPException(409, detail={"code": "reference_already_exists"})
        else:
            limit = PLANNING_LIMITS["reference_runs"]
            if query.count() >= limit:
                raise HTTPException(
                    409, detail={"code": "experiment_reference_capacity_exceeded", "limit": limit}
                )
            reference = ExperimentReferenceRun(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                run_id=run_id,
                label=context.request.body["label"],
                position=context.request.body["position"],
                added_change_id=change_id,
            )
            db.add(reference)
            before["reference"] = None
            after["reference"] = {
                "id": str(reference.id),
                "run_id": str(run_id),
                "label": reference.label,
                "position": reference.position,
            }
    return publish_experiment_change(db, context, experiment, before, after, change_id=change_id)
