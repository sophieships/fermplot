"""Read response publication run membership."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.run_status import ARCHIVED_RUN_STATUS
from app.models.domain import (
    Experiment,
    ExperimentReferenceRun,
    ResponseJob,
    Run,
    experiment_editable,
)


def response_run_state(db: Session, job: ResponseJob) -> tuple[bool, bool]:
    """Read study editability and live run membership for publication."""
    run = db.execute(select(Run).where(Run.id == job.run_id)).scalar_one()
    referenced = (
        db.execute(
            select(ExperimentReferenceRun.id).where(
                ExperimentReferenceRun.experiment_id == job.experiment_id,
                ExperimentReferenceRun.run_id == job.run_id,
                ExperimentReferenceRun.removed_at.is_(None),
            )
        ).scalar_one_or_none()
        is not None
    )
    status = db.scalar(
        select(Experiment.status).where(
            Experiment.id == job.experiment_id,
            Experiment.workspace_id == job.workspace_id,
        )
    )
    editable = status is not None and experiment_editable(status)
    member = run.status != ARCHIVED_RUN_STATUS and (
        run.experiment_id == job.experiment_id or referenced
    )
    return editable, member
