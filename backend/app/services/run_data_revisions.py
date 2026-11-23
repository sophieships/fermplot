"""Atomic scientific freshness revisions for run plot inputs."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.domain import Run
from app.schemas.data_revision import RunDataRevision


def bump_run_data_revisions(
    db: Session,
    *,
    workspace_id: UUID,
    run_ids: Iterable[UUID],
) -> tuple[RunDataRevision, ...]:
    """Atomically increment each distinct run's data revision once, in canonical UUID order.

    Raises:
        RuntimeError: If any requested run was not updated in the workspace.
    """
    normalized_ids = tuple(sorted(set(run_ids), key=lambda run_id: run_id.int))
    if not normalized_ids:
        return ()

    target_runs = (
        select(Run.id)
        .where(
            Run.workspace_id == workspace_id,
            Run.id.in_(normalized_ids),
        )
        .order_by(Run.id)
        .with_for_update()
        .cte("target_runs")
    )
    complete_target = (
        select(func.count())
        .select_from(target_runs)
        .scalar_subquery()
        == len(normalized_ids)
    )
    statement = (
        update(Run)
        .where(
            Run.workspace_id == workspace_id,
            Run.id.in_(select(target_runs.c.id)),
            complete_target,
        )
        .values(data_revision=Run.data_revision + 1)
        .returning(Run.id, Run.data_revision)
        .execution_options(synchronize_session=False, autoflush=False)
    )
    rows = db.execute(statement).all()
    returned = {row.id: row.data_revision for row in rows}

    if len(rows) != len(normalized_ids) or set(returned) != set(normalized_ids):
        raise RuntimeError("Run data revision bump did not update every requested run")

    return tuple(
        RunDataRevision(run_id=run_id, data_revision=returned[run_id])
        for run_id in normalized_ids
    )
