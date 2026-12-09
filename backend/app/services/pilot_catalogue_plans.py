"""Trusted registration and activation of reviewed pilot catalogue plans.

Registration is a private operator database operation. The plan's reviewer field is a
recorded human-review assertion; nothing here treats it as a permission. Admission and
publication read the active registration under a shared lock and refuse when it is
absent or superseded. Admission also checks the catalogue rows the plan approves.
"""

import json
from dataclasses import dataclass
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import ASCII_COMPACT_FINITE_STR, canonical_digest, signed_lock_key
from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditAction,
    PilotCatalogueRegistration,
    TargetType,
)
from app.schemas.catalogue_readiness import PLAN_SCHEMA_VERSION, PilotCataloguePlan
from app.schemas.catalogue_status import PilotPlanState
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import (
    CatalogueTooLarge,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.response_input_digests import ResponseCatalogue
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch
from app.services.scientific_rate_units import load_rate_units


class PlanRegistrationError(Exception):
    """The supplied plan failed validation against the current catalogue."""

    def __init__(self, report: dict) -> None:
        super().__init__("pilot catalog plan is not ready")
        self.report = report


@dataclass(frozen=True)
class ActivePlan:
    """The registration that currently admits new scalar work and its control revision."""

    registration: PilotCatalogueRegistration
    control_revision: int


def canonical_plan(plan: PilotCataloguePlan) -> tuple[dict, str]:
    """Return the plan's canonical JSON and the digest the validation report uses."""
    payload = plan.model_dump(mode="json")
    return payload, canonical_digest(payload, ASCII_COMPACT_FINITE_STR)


def register_pilot_plan(
    db: Session, *, plan: PilotCataloguePlan, operator: str, activate: bool
) -> tuple[PilotCatalogueRegistration, dict]:
    """Validate, register and optionally activate a reviewed plan in the caller's transaction.

    Raises:
        PlanRegistrationError: Validation found concrete issues; nothing is written.
        CatalogueEpochChanged: The catalogue changed during validation.
    """
    # The control row is taken before the catalogue fence, the same order publication
    # uses (active plan → catalogue).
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
        catalogue = load_bounded_catalogue(db)
        rate_units = load_rate_units(db)
    except CatalogueTooLarge as exc:
        raise PlanRegistrationError(
            {"ready": False, "issues": [{"code": "catalogue_too_large", "detail": str(exc)}]}
        ) from exc
    report = validate_pilot_catalogue(plan, *catalogue, rate_units=rate_units)
    if not report["ready"]:
        raise PlanRegistrationError(report)
    _, units, aliases, _, _ = catalogue
    approved_catalogue = ResponseCatalogue(db, units, aliases).plan_dependencies(plan)
    payload, digest = canonical_plan(plan)
    registration_key = signed_lock_key(f"pilot-catalogue-registration:{digest}:{epoch}".encode())
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": registration_key})
    fence_catalog_epoch(db, epoch)
    ctx = AuditContext(actor_name=operator, source="system")
    registration = db.execute(
        select(PilotCatalogueRegistration).where(
            PilotCatalogueRegistration.plan_digest == digest,
            PilotCatalogueRegistration.catalogue_epoch == epoch,
        )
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
                "approved_catalogue_digest": approved_catalogue["digest"],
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
            approved_catalogue=approved_catalogue,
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
    active.changed_at = utc_now()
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


def current_schema(plan: dict) -> bool:
    """Whether stored plan JSON has the schema this release admits under."""
    return plan.get("schema_version") == PLAN_SCHEMA_VERSION


def active_plan(db: Session, *, lock: bool = False) -> ActivePlan | None:
    """Return the active current-schema registration, share-locking the control row if asked."""
    statement = select(ActivePilotCataloguePlan).where(ActivePilotCataloguePlan.id == 1)
    if lock:
        statement = statement.with_for_update(read=True)
    with db.no_autoflush:
        active = db.execute(statement).scalar_one()
        if active.registration_id is None:
            return None
        registration = db.get_one(PilotCatalogueRegistration, active.registration_id)
    if not current_schema(registration.plan):
        return None
    return ActivePlan(registration=registration, control_revision=active.control_revision)


def active_plan_registration(db: Session) -> PilotCatalogueRegistration | None:
    """Read the selected registration, including one that no longer admits work."""
    return db.scalar(
        select(PilotCatalogueRegistration)
        .join(
            ActivePilotCataloguePlan,
            ActivePilotCataloguePlan.registration_id == PilotCatalogueRegistration.id,
        )
        .where(ActivePilotCataloguePlan.id == 1)
    )


def active_plan_state(db: Session) -> PilotPlanState:
    """Report whether the active registration still admits work under this catalogue."""
    registration = active_plan_registration(db)
    if registration is None:
        return "none"
    if not current_schema(registration.plan):
        return "stale"
    if changed_plan_rows(db, registration, read_catalog_epoch(db)) is not None:
        return "stale"
    return "current"


def changed_plan_rows(
    db: Session,
    registration: PilotCatalogueRegistration,
    epoch: int,
    *,
    catalogue: ResponseCatalogue | None = None,
) -> list[dict[str, str]] | None:
    """Return changed row keys, an empty list for a legacy registration, or None if current."""
    approved = registration.approved_catalogue
    if approved is None:
        return []
    if registration.catalogue_epoch == epoch:
        return None
    current = (catalogue or ResponseCatalogue.load(db)).plan_dependencies(
        registered_plan(registration)
    )
    if current["digest"] == approved["digest"]:
        return None
    changed = []
    for table, rows in current["rows"].items():
        before = approved["rows"][table]
        changed.extend(
            {"table": table, "key": key}
            for key in sorted(rows.keys() | before.keys())
            if rows.get(key) != before.get(key)
        )
    return changed


def require_current_plan_catalogue(
    db: Session, registration: PilotCatalogueRegistration, epoch: int
) -> None:
    """Refuse scientific work when its approved catalogue rows no longer match."""
    changed_rows = changed_plan_rows(db, registration, epoch)
    if changed_rows is not None:
        detail = (
            {"changed_rows": changed_rows} if changed_rows else {"reason": "registration_required"}
        )
        raise HTTPException(409, detail={"code": "pilot_plan_stale", **detail})


def plan_admission_refusal(plan: dict, *, spec: ScientificSpecV1) -> str | None:
    """Require the exact reviewed observation basis and rate result tuple when applicable."""
    approvals = {approval["metric_id"]: approval for approval in plan["metrics"]}
    approval = approvals.get(str(spec.input.metric_id))
    if approval is None:
        return "metric_not_approved"
    basis = evaluator_input_basis(spec)
    paired_titer = spec.input.titer_basis in {"cell_content", "mass_fraction"}
    if basis.dimensionless or (
        not paired_titer
        and str(basis.unit_id)
        not in {
            approval["canonical_unit_id"],
            *approval["source_unit_ids"],
        }
    ):
        return "output_conversion_not_approved"
    if spec.calculation.method == "rate:v1":
        rate = next(
            (
                rate
                for rate in approval.get("rate_approvals", ())
                if rate["fit"] == spec.calculation.parameters.fit
                and rate["input_basis"] == basis.model_dump(mode="json")
                and rate["output_unit_id"] == str(spec.output.unit_id)
            ),
            None,
        )
        if rate is None:
            return "rate_not_approved"
        pins = {pin["output_unit_id"]: pin for pin in plan.get("rate_units", ())}
        pin = pins.get(str(spec.output.unit_id))
        numerator = (
            str(basis.unit_id) if basis.unit_id is not None and rate["fit"] == "linear" else None
        )
        if pin is None or pin["numerator_unit_id"] != numerator:
            return "rate_unit_incompatible"
    return None
