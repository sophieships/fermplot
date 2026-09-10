"""Trusted registration and activation of reviewed pilot catalogue plans.

Registration is a private operator database operation. The plan's reviewer field is a
recorded human-review assertion; nothing here treats it as a permission. Admission and
publication read the active registration under a shared lock and refuse when it is
absent, superseded or pinned to a catalogue epoch that has since changed.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditAction,
    PilotCatalogueRegistration,
    TargetType,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import (
    CatalogueTooLarge,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch


class PlanRegistrationError(Exception):
    """The supplied plan failed validation against the current catalogue."""

    def __init__(self, report: dict) -> None:
        super().__init__("pilot catalogue plan is not ready")
        self.report = report


@dataclass(frozen=True)
class ActivePlan:
    """The registration that currently admits new scalar work and its control revision."""

    registration: PilotCatalogueRegistration
    control_revision: int


def canonical_plan(plan: PilotCataloguePlan) -> tuple[dict, str]:
    """Return the plan's canonical JSON and the digest the validation report uses."""
    payload = plan.model_dump(mode="json")
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False
    )
    return payload, hashlib.sha256(encoded.encode()).hexdigest()


def register_pilot_plan(
    db: Session, *, plan: PilotCataloguePlan, operator: str, activate: bool
) -> tuple[PilotCatalogueRegistration, dict]:
    """Validate, register and optionally activate a reviewed plan in the caller's transaction.

    Raises:
        PlanRegistrationError: Validation found concrete issues; nothing is written.
        CatalogueEpochChanged: The catalogue changed during validation.
    """
    # The control row is taken before the catalogue fence and audit chain, the same
    # order publication uses (active plan → catalogue → audit).
    active = (
        db.execute(
            select(ActivePilotCataloguePlan)
            .where(ActivePilotCataloguePlan.id == 1)
            .with_for_update()
        ).scalar_one()
        if activate
        else None
    )
    epoch = read_catalog_epoch(db)
    try:
        metrics, units, aliases = load_bounded_catalogue(db)
    except CatalogueTooLarge as exc:
        raise PlanRegistrationError(
            {"ready": False, "issues": [{"code": "catalogue_too_large", "detail": str(exc)}]}
        ) from exc
    report = validate_pilot_catalogue(plan, metrics, units, aliases)
    if not report["ready"]:
        raise PlanRegistrationError(report)
    payload, digest = canonical_plan(plan)
    fence_catalog_epoch(db, epoch)
    ctx = AuditContext(actor_name=operator, source="system")
    registration = db.execute(
        select(PilotCatalogueRegistration).where(PilotCatalogueRegistration.plan_digest == digest)
    ).scalar_one_or_none()
    if registration is None:
        registration_id = uuid4()
        audit_id = stage_required_audit(
            db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type=TargetType.PILOT_CATALOGUE_PLAN,
            target_id=str(registration_id),
            after={
                "plan_digest": digest,
                "catalogue_digest": report["catalogue_digest"],
                "catalogue_epoch": str(epoch),
                "reviewer": plan.reviewer,
                "reviewed_at": plan.reviewed_at.isoformat(),
                "approved_metric_ids": report["approved_metric_ids"],
                "operator": operator,
            },
        )
        registration = PilotCatalogueRegistration(
            id=registration_id,
            plan=payload,
            plan_digest=digest,
            catalogue_digest=report["catalogue_digest"],
            catalogue_epoch=epoch,
            reviewer=plan.reviewer,
            reviewed_at=plan.reviewed_at,
            operator_actor=operator,
            audit_log_id=audit_id,
        )
        db.add(registration)
        db.flush()
    if active is not None:
        activate_registration(db, registration, operator=operator, active=active)
    return registration, report


def activate_registration(
    db: Session,
    registration: PilotCatalogueRegistration,
    *,
    operator: str,
    active: ActivePilotCataloguePlan,
) -> ActivePilotCataloguePlan:
    """Point the already-locked singleton control row at ``registration`` and audit it."""
    if active.registration_id == registration.id:
        return active
    before = {
        "registration_id": str(active.registration_id) if active.registration_id else None,
        "control_revision": str(active.control_revision),
    }
    active.registration_id = registration.id
    active.control_revision += 1
    active.changed_at = datetime.now(timezone.utc)
    db.flush()
    stage_required_audit(
        db,
        ctx=AuditContext(actor_name=operator, source="system"),
        action=AuditAction.UPDATE,
        target_type=TargetType.PILOT_CATALOGUE_PLAN,
        target_id=str(registration.id),
        before=before,
        after={
            "registration_id": str(registration.id),
            "control_revision": str(active.control_revision),
            "plan_digest": registration.plan_digest,
            "operator": operator,
        },
    )
    return active


def registered_plan(registration: PilotCatalogueRegistration) -> PilotCataloguePlan:
    """Rebuild the strict plan model from its retained JSON through the JSON path."""
    return PilotCataloguePlan.model_validate_json(json.dumps(registration.plan))


def active_plan(db: Session, *, lock: bool = False) -> ActivePlan | None:
    """Return the active registration, holding a shared lock on the control row when asked."""
    statement = select(ActivePilotCataloguePlan).where(ActivePilotCataloguePlan.id == 1)
    if lock:
        statement = statement.with_for_update(read=True)
    with db.no_autoflush:
        active = db.execute(statement).scalar_one()
        if active.registration_id is None:
            return None
        registration = db.get(PilotCatalogueRegistration, active.registration_id)
    return ActivePlan(registration=registration, control_revision=active.control_revision)


def plan_admission_refusal(
    plan: dict, *, metric_id: UUID, output_unit_id: UUID | None, output_dimensionless: bool
) -> str | None:
    """Return why the plan does not cover a spec's metric and output identity, or None."""
    approvals = {approval["metric_id"]: approval for approval in plan["metrics"]}
    approval = approvals.get(str(metric_id))
    if approval is None:
        return "metric_not_approved"
    if output_dimensionless != approval["dimensionless"]:
        return "output_conversion_not_approved"
    if output_dimensionless:
        return None
    output = str(output_unit_id)
    if output == approval["canonical_unit_id"] or output in approval["source_unit_ids"]:
        return None
    return "output_conversion_not_approved"
