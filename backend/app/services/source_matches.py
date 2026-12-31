"""Match original file checksums to current sources within one workspace."""

from uuid import UUID

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.sql.selectable import Subquery

from app.core.ingestion_status import INGESTION_FAILED
from app.models.domain import DataSource, IngestionJob


def active_source() -> ColumnElement[bool]:
    """A source with no jobs or at least one job that did not fail."""
    has_job = exists().where(IngestionJob.data_source_id == DataSource.id)
    has_live_job = exists().where(
        IngestionJob.data_source_id == DataSource.id,
        ~INGESTION_FAILED.sql(IngestionJob.status),
    )
    return or_(~has_job, has_live_job)


def live_successors(
    checksums: set[str], *, workspace_id: UUID, run_id: UUID | None = None
) -> Subquery:
    """Follow a withdrawn checksum through any subsequent moves and version swaps."""
    prior = select(
        DataSource.checksum.label("digest"), DataSource.replaced_by_id.label("next_id")
    ).where(
        DataSource.workspace_id == workspace_id,
        DataSource.checksum.in_(checksums),
        DataSource.removed_at.is_not(None),
        DataSource.replaced_by_id.is_not(None),
    )
    if run_id is not None:
        prior = prior.where(DataSource.run_id == run_id)
    chain = prior.cte(recursive=True)
    chain = chain.union(
        select(chain.c.digest, DataSource.replaced_by_id)
        .join(DataSource, DataSource.id == chain.c.next_id)
        .where(DataSource.workspace_id == workspace_id, DataSource.replaced_by_id.is_not(None))
    )
    return (
        select(chain.c.digest, DataSource.id.label("source_id"))
        .join(DataSource, DataSource.id == chain.c.next_id)
        .where(
            DataSource.workspace_id == workspace_id,
            DataSource.removed_at.is_(None),
            active_source(),
        )
        .subquery()
    )


def matching_sources(workspace_id: UUID, checksums: set[str]) -> Subquery:
    """Keep each requested digest even when a replacement has different bytes."""
    successors = live_successors(checksums, workspace_id=workspace_id)
    return (
        select(DataSource.checksum.label("digest"), DataSource.id.label("source_id"))
        .where(
            DataSource.workspace_id == workspace_id,
            DataSource.checksum.in_(checksums),
            DataSource.removed_at.is_(None),
        )
        .union(select(successors.c.digest, successors.c.source_id))
        .subquery()
    )
