"""Bounded workspace-admin confirmation of source observations without units."""

from time import monotonic
from uuid import UUID

from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Measurement, Run
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit_context import AuditContext
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.scientific_readiness import (
    BATCH_SIZE,
    ReadinessInventory,
    ReadinessRecord,
    apply_readiness_batch,
    readiness_digest,
)


class UnitlessReviewRefused(Refusal):
    """The run's withheld observations cannot be confirmed as unitless as requested."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(RefusalKind.CONFLICT, code, text=message, message=message)


def _active_catalogue(db: Session, *, lock: bool = False) -> PilotCataloguePlan | None:
    active = active_plan(db, lock=lock)
    return registered_plan(active.registration) if active is not None else None


def unitless_reviewable_metric_ids(db: Session) -> list[UUID]:
    """Return the metrics the active reviewed catalogue approves as dimensionless."""
    plan = _active_catalogue(db)
    if plan is None:
        return []
    return sorted(item.metric_id for item in plan.metrics if item.canonical_unit_id is None)


def prepare_dimensionless_review(db: Session, run: Run, metric_id: UUID, *, lock: bool = False):
    """Pin at most one existing operator-review batch for an approved unitless metric."""
    plan = _active_catalogue(db, lock=lock)
    if plan is None:
        raise UnitlessReviewRefused(
            "scientific_catalogue_required", "An active reviewed scientific catalogue is required."
        )
    approval = next((item for item in plan.metrics if item.metric_id == metric_id), None)
    if approval is None or approval.canonical_unit_id is not None:
        raise UnitlessReviewRefused(
            "metric_not_unitless",
            "This metric is not approved as unitless in the scientific catalogue.",
        )
    deadline = monotonic() + 20
    inventory = ReadinessInventory(db, run.workspace_id, plan, deadline=deadline)
    query = inventory.measurement_query().where(
        Measurement.run_id == run.id,
        Measurement.measurement_type_id == metric_id,
    )
    # Select withheld rows before the limit so an approved batch does not mask the next one.
    rows = db.execute(
        query.where(query.selected_columns.unit_reason == "reported_unit_missing")
        .order_by(Measurement.id)
        .limit(BATCH_SIZE)
        .execution_options(populate_existing=True)
    ).all()
    if not rows:
        raise UnitlessReviewRefused(
            "unitless_review_empty", "No observations with missing units remain for this metric."
        )
    records = [ReadinessRecord(*row) for row in rows]
    observations = [inventory.classify(record) for record in records]
    if any(row.status != "safe" or row.action != "admit" for row in observations):
        raise UnitlessReviewRefused(
            "unitless_evidence_unsupported",
            "The retained source evidence does not support a unitless confirmation.",
        )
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
    ctx: AuditContext,
):
    """Revalidate the displayed batch and publish through the existing audited review path."""
    plan, batch, current_digest, deadline, _ = prepare_dimensionless_review(
        db,
        run,
        metric_id,
        lock=True,
    )
    if current_digest != digest:
        raise UnitlessReviewRefused(
            "unitless_review_changed",
            "The data or catalogue changed. Review the current observations again.",
        )
    return apply_readiness_batch(
        db,
        batch,
        plan,
        expected_digest=digest,
        ctx=ctx,
        reason="Workspace admin explicitly confirmed these source observations as unitless.",
        enqueue_repair=False,
        deadline=deadline,
    )
