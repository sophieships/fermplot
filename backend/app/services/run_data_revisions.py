"""Atomic scientific freshness revisions for run plot inputs."""

from collections.abc import Iterable
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.domain import Run

_POSTGRES_BIGINT_MAX = 2**63 - 1


class RunDataRevision(BaseModel):
    """One run and its resulting persisted scientific freshness revision."""

    model_config = ConfigDict(frozen=True)

    run_id: UUID
    data_revision: Annotated[
        int,
        Field(strict=True, ge=0, le=_POSTGRES_BIGINT_MAX),
    ]

    @field_serializer("data_revision", when_used="json")
    def _serialize_data_revision(self, value: int) -> str:
        return str(value)


def bump_run_data_revisions(
    db: Session,
    *,
    workspace_id: UUID,
    run_ids: Iterable[UUID],
) -> tuple[RunDataRevision, ...]:
    """Atomically increment each distinct workspace-scoped run once.

    Args:
        db: The caller-owned transaction session.
        workspace_id: Workspace that must own every requested run.
        run_ids: Runs whose persisted plot inputs changed.

    Returns:
        Resulting revisions in canonical UUID order.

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
