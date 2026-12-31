"""Installation-wide calculation decisions made from the Metrics screen."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.db.scientific_read import read_catalog_epoch
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import ActivePilotCataloguePlan, MeasurementType, Unit
from app.schemas.catalogue_readiness import (
    PLAN_SCHEMA_VERSION,
    PilotCataloguePlan,
    PilotMetricApproval,
)
from app.schemas.metrics import CalculationReview, MetricApproval
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.catalogue_validation import CatalogueTooLarge, InvalidChain, chain_identity
from app.services.pilot_catalogue_plans import PlanRegistrationError, register_pilot_plan
from app.services.pilot_plan_selection import active_plan_registration, current_plan, current_schema
from app.services.scientific_catalog import fence_catalog_epoch


def reviewed_inputs(db: Session, epoch: int) -> dict[UUID, PilotMetricApproval]:
    registration = active_plan_registration(db)
    if registration is None or not current_schema(registration.plan):
        return {}
    return {m.metric_id: m for m in current_plan(db, registration, epoch).metrics}


def calculation_review(db: Session, metric: MeasurementType, epoch: int) -> CalculationReview:
    """Bind the choice to the metric, catalogue and active plan the administrator sees."""
    registration = active_plan_registration(db)
    if registration is not None and not current_schema(registration.plan):
        return CalculationReview(status="operator_review")
    unit_id = metric.default_unit_id
    if unit_id is None:
        return CalculationReview(status="needs_unit")
    units = {unit.id: unit for unit in db.scalars(select(Unit))}
    try:
        root, factor, offset = chain_identity(unit_id, units)
    except InvalidChain:
        return CalculationReview(status="invalid_unit")
    unit = units[unit_id]
    approved = None
    if registration is not None:
        approved = next(
            (m for m in current_plan(db, registration, epoch).metrics if m.metric_id == metric.id),
            None,
        )
    return CalculationReview(
        status="approved" if approved else "pending",
        unit=unit.symbol,
        dimension=unit.unit_type,
        conversion=f"× {factor} + ({offset}) → {units[root].symbol}" if root != unit_id else None,
        source_units=sorted(units[key].symbol for key in approved.source_unit_ids)
        if approved
        else None,
        absent_unit=approved.absent_unit if approved else None,
        review_digest=canonical_digest(
            [
                metric.id,
                metric.current_version,
                unit_id,
                epoch,
                registration.id if registration is not None else None,
            ],
            ASCII_COMPACT_STR,
        )
        if not approved
        and metric.is_active
        and metric.is_reviewed
        and metric.data_type == "numeric"
        else None,
    )


def approve_metric(
    db: Session, metric: MeasurementType, choice: MetricApproval, audit: AuditContext
) -> None:
    """Activate one reviewed canonical input alongside only still-current approvals."""
    db.get_one(ActivePilotCataloguePlan, 1, with_for_update=True)
    epoch = read_catalog_epoch(db)
    db.refresh(metric)
    review = calculation_review(db, metric, epoch)
    unit_id = metric.default_unit_id
    if choice.review_digest != review.review_digest or unit_id is None:
        raise Refusal(RefusalKind.CONFLICT, "metric_review_changed")
    registration = active_plan_registration(db)
    previous = (
        current_plan(db, registration, epoch, renewing=metric) if registration is not None else None
    )
    carry = {m.metric_id: m for m in previous.metrics} if previous else {}
    original = carry.pop(metric.id, None)
    approval = PilotMetricApproval(
        metric_id=metric.id,
        canonical_unit_id=unit_id,
        source_unit_ids=original.source_unit_ids if original else [unit_id],
        rate_approvals=original.rate_approvals if original else None,
        repeat_limit=original.repeat_limit if original else None,
        conversions=original.conversions if original else [],
        absent_unit=choice.absent_unit,
        rationale=f"{audit.actor_name} approved {metric.code}: {review.unit} ({review.dimension}).",
    )
    try:
        digest = catalogue_snapshot(*load_bounded_catalogue(db))["catalogue_digest"]
        plan = PilotCataloguePlan(
            schema_version=PLAN_SCHEMA_VERSION,
            expected_catalogue_digest=digest,
            reviewer=audit.actor_name,
            reviewed_at=utc_now(),
            metrics=[*carry.values(), approval],
            rate_units=previous.rate_units if previous else None,
        )
        register_pilot_plan(db, plan=plan, operator=audit.actor_name, activate=True, audit=audit)
        fence_catalog_epoch(db, epoch)
    except (CatalogueTooLarge, PlanRegistrationError) as exc:
        raise Refusal(RefusalKind.CONFLICT, "metric_approval_invalid") from exc
