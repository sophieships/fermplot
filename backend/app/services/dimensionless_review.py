"""Bounded workspace-admin confirmation of source observations without units."""

from time import monotonic
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import Measurement, Run
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.scientific_readiness import (
    BATCH_SIZE,
    ReadinessInventory,
    ReadinessRecord,
    apply_readiness_batch,
    readiness_digest,
)


def prepare_dimensionless_review(db: Session, run: Run, metric_id: UUID, *, lock: bool = False):
    """Pin at most one existing operator-review batch for an approved unitless metric."""
    active = active_plan(db, lock=lock)
    if active is None:
        raise ValueError("An active reviewed scientific catalogue is required.")
    plan = registered_plan(active.registration)
    approval = next((item for item in plan.metrics if item.metric_id == metric_id), None)
    if approval is None or not approval.dimensionless:
        raise ValueError("This metric is not approved as unitless in the scientific catalogue.")
    deadline = monotonic() + 20
    inventory = ReadinessInventory(db, run.workspace_id, plan, deadline=deadline)
    query = inventory.measurement_query().where(
        Measurement.run_id == run.id,
        Measurement.measurement_type_id == metric_id,
    )
    # Select withheld rows before the limit so an approved batch does not mask the next one.
    reason = list(query.selected_columns)[-1]
    rows = db.execute(
        query.where(reason == "reported_unit_missing")
        .order_by(Measurement.id)
        .limit(BATCH_SIZE)
        .execution_options(populate_existing=True)
    ).all()
    if not rows:
        raise ValueError("No observations with missing units remain for this metric.")
    records = [ReadinessRecord(*row) for row in rows]
    observations = [inventory.classify(record) for record in records]
    if any(row.status != "safe" or row.action != "admit" for row in observations):
        raise ValueError("The retained source evidence does not support a unitless confirmation.")
    batch = inventory._batch(run.id, run.data_revision, observations)
    digest = readiness_digest(batch.model_dump(mode="json"))
    sources = sorted(
        {f"{record.source.source_name}: {record.raw.column_name}" for record in records}
    )
    return plan, batch, digest, deadline, sources


def confirm_dimensionless_review(
    db: Session,
    run: Run,
    metric_id: UUID,
    *,
    digest: str,
    actor: str,
):
    """Revalidate the displayed batch and publish through the existing audited review path."""
    plan, batch, current_digest, deadline, _ = prepare_dimensionless_review(
        db,
        run,
        metric_id,
        lock=True,
    )
    if current_digest != digest:
        raise ValueError("The data or catalogue changed. Review the current observations again.")
    return apply_readiness_batch(
        db,
        batch,
        plan,
        expected_digest=digest,
        actor=actor,
        reason="Workspace admin explicitly confirmed these source observations as unitless.",
        enqueue_repair=False,
        deadline=deadline,
    )
