"""Atomic scientific freshness revisions for run plot inputs."""

from collections.abc import Iterable
import re
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.domain import Run

POSTGRES_BIGINT_MAX = 2**63 - 1
DATA_REVISION_WIRE_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,18})$")

DataRevision = Annotated[
    int,
    Field(strict=True, ge=0, le=POSTGRES_BIGINT_MAX),
    PlainSerializer(str, return_type=str, when_used="json"),
]


def parse_data_revision_wire(value: str) -> int:
    """Parse one canonical JSON/query-wire revision without accepting numeric aliases."""
    if not DATA_REVISION_WIRE_PATTERN.fullmatch(value):
        raise ValueError("rev must be a canonical nonnegative decimal revision")
    revision = int(value)
    if revision > POSTGRES_BIGINT_MAX:
        raise ValueError("rev exceeds PostgreSQL BIGINT")
    return revision


class RunDataRevision(BaseModel):
    """One run and its resulting persisted scientific freshness revision."""

    model_config = ConfigDict(frozen=True)

    run_id: UUID
    data_revision: DataRevision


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
