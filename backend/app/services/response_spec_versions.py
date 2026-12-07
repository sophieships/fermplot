"""Read the latest immutable specification versions of response definitions."""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models.domain import ExperimentResponseSpecVersion


def latest_spec_version(db: Session, response_id: UUID) -> ExperimentResponseSpecVersion:
    """Return the response's active (highest) spec version."""
    return db.execute(
        select(ExperimentResponseSpecVersion)
        .where(ExperimentResponseSpecVersion.response_id == response_id)
        .order_by(ExperimentResponseSpecVersion.version.desc())
        .limit(1)
    ).scalar_one()


def latest_spec_versions(
    response_ids: Collection[UUID] | None = None,
) -> Select[tuple[ExperimentResponseSpecVersion]]:
    """Select the active (highest) spec version of each named response, one row apiece."""
    statement = (
        select(ExperimentResponseSpecVersion)
        .distinct(ExperimentResponseSpecVersion.response_id)
        .order_by(
            ExperimentResponseSpecVersion.response_id,
            ExperimentResponseSpecVersion.version.desc(),
        )
    )
    if response_ids is not None:
        statement = statement.where(ExperimentResponseSpecVersion.response_id.in_(response_ids))
    return statement
