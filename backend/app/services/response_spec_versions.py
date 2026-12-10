"""Read the latest immutable specification versions of response definitions."""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.models.domain import ExperimentResponseDefinition, ExperimentResponseSpecVersion
from app.schemas.response_templates import HARVEST_TITER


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
) -> Select[ExperimentResponseSpecVersion]:
    """Select the active (highest) spec version of each named response, one row apiece."""
    statement = (
        select(ExperimentResponseSpecVersion)
        .ext(distinct_on(ExperimentResponseSpecVersion.response_id))
        .order_by(
            ExperimentResponseSpecVersion.response_id,
            ExperimentResponseSpecVersion.version.desc(),
        )
    )
    if response_ids is not None:
        statement = statement.where(ExperimentResponseSpecVersion.response_id.in_(response_ids))
    return statement


def count_harvest_titer_responses(db: Session, metric_id: UUID) -> int:
    """Count non-retired harvest titer responses whose latest spec selects this metric."""
    definitions = select(ExperimentResponseDefinition.id).where(
        ExperimentResponseDefinition.quantity == HARVEST_TITER.quantity,
        ExperimentResponseDefinition.retired_at.is_(None),
    )
    spec = ExperimentResponseSpecVersion
    latest = (
        latest_spec_versions()
        .with_only_columns(spec.response_id, spec.metric_id)
        .where(spec.response_id.in_(definitions))
        .subquery()
    )
    return db.execute(
        select(func.count()).select_from(latest).where(latest.c.metric_id == metric_id)
    ).scalar_one()
