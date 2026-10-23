"""Check screening study capacity and eligible runs."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.run_status import ARCHIVED_RUN_STATUS
from app.models.domain import Experiment, ExperimentDesignUnit, ExperimentReferenceRun, Run
from app.services.screening_csv import ScreeningProblem


MAX_CULTURE_POSITIONS = 500


def culture_capacity_problems(
    db: Session, workspace_id: UUID, experiment: Experiment, incoming: int
) -> list[ScreeningProblem]:
    """Report whether incoming cultures exceed the experiment capacity."""
    positions = db.execute(
        select(func.count(ExperimentDesignUnit.id)).where(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment.id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.placement.isnot(None),
        )
    ).scalar_one()
    homes = db.execute(
        select(func.count(Run.id)).where(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment.id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
    ).scalar_one()
    problems = []
    if positions > MAX_CULTURE_POSITIONS:
        problems.append(
            ScreeningProblem(
                "study_positions_exceeded",
                f"The study declares {positions} placed positions; the limit is "
                f"{MAX_CULTURE_POSITIONS}",
            )
        )
    if homes + incoming > MAX_CULTURE_POSITIONS:
        problems.append(
            ScreeningProblem(
                "study_capacity_exceeded",
                f"The study holds {homes} executions and the file adds {incoming}; the limit "
                f"is {MAX_CULTURE_POSITIONS}",
            )
        )
    return problems


def eligible_run_ids(db: Session, workspace_id: UUID, experiment_id: UUID) -> set[UUID]:
    """Return active home and reference runs in the experiment."""
    homes = db.execute(
        select(Run.id).where(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment_id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
    ).scalars()
    references = db.execute(
        select(ExperimentReferenceRun.run_id).where(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.removed_at.is_(None),
        )
    ).scalars()
    return set(homes) | set(references)
