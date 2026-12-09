"""Activate the reviewed rate results: the 1/h unit, rate-unit pins and plan rate approvals.

One transaction creates the inverse-hour root unit when it is absent, pins g/L/h as the
slope of g/L per native hour and 1/h as a log-linear slope per native hour, then registers
and activates a copy of the active pilot plan that adds the reviewed rate approvals. Every
existing approval, the old registrations and all stored values are kept. Without
``--apply`` the same transaction runs and is rolled back, so the report previews the
outcome exactly.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.db.engines import create_utc_engine
from app.db.transaction_budget import transaction_budget
from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditAction,
    PilotCatalogueRegistration,
    TargetType,
    Unit,
    UnitAlias,
)
from app.schemas.catalogue_readiness import (
    PLAN_SCHEMA_VERSION,
    PilotCataloguePlan,
    PilotMetricApproval,
    RateApproval,
    RateUnitPin,
)
from app.schemas.scientific_specs import SpecOutput
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.pilot_plan_selection import current_schema
from app.services.scientific_catalog import stale_observation_count, unit_evidence_fingerprints
from app.services.scientific_rate_units import (
    load_rate_units,
    lock_rate_catalogue_write,
    set_rate_unit,
)
from app.services.unit_resolution import symbol_lookup_key

CONCENTRATION = "g/L"
VOLUMETRIC_RATE = "g/L/h"
INVERSE_HOUR = "1/h"

LINEAR_METRICS = (
    "product_concentration",
    "penicillin_conc",
    "glucose",
    "glycerol_conc",
    "lactose_conc",
    "methanol_conc",
)
LOG_LINEAR_METRICS = ("dry_cell_weight", "viable_cell_density", "od_600")

APPARENT = (
    "In fed-batch runs dC/dt includes dilution by the feed, so the result is an apparent rate."
)
LINEAR_RATIONALE = (
    "{code}: the linear least-squares slope of the g/L concentration per "
    "native hour is a volumetric rate in g/L/h. " + APPARENT
)
LOG_RATIONALE = (
    "{code}: the natural-log slope of the biomass signal per native hour is the "
    "specific growth rate in 1/h. The signal is a ratio scale, so the log fit "
    "holds only over the exponential window with positive values; nonpositive "
    "values are excluded. " + APPARENT
)
PIN_RATIONALE = {
    VOLUMETRIC_RATE: "g/L/h is the slope of g/L per native hour (fermplot #850).",
    INVERSE_HOUR: "1/h is the log-linear slope of a ratio-scale signal per native hour "
    "(fermplot #850).",
}


class RateActivationError(ValueError):
    """The catalogue or the active plan does not match the reviewed assumptions."""


def _root_unit(db: Session, symbol: str) -> Unit:
    unit = db.scalar(select(Unit).where(Unit.symbol == symbol))
    if unit is None or unit.base_unit_id is not None:
        raise RateActivationError(f"Expected an existing root unit '{symbol}'")
    return unit


def _inverse_hour(db: Session, actor: str) -> tuple[Unit, bool]:
    """Return the 1/h root unit, creating and auditing it when absent."""
    key = symbol_lookup_key(INVERSE_HOUR)
    units = [unit for unit in db.scalars(select(Unit)) if symbol_lookup_key(unit.symbol) == key]
    aliases = [
        alias.alias
        for alias in db.scalars(select(UnitAlias))
        if symbol_lookup_key(alias.alias) == key
    ]
    if aliases or len(units) > 1 or any(unit.symbol != INVERSE_HOUR for unit in units):
        raise RateActivationError("Another unit or alias already claims the 1/h symbol")
    if units:
        if units[0].base_unit_id is not None:
            raise RateActivationError("The existing 1/h unit is not a root unit")
        return units[0], False
    unit = Unit(id=uuid4(), symbol=INVERSE_HOUR, name="per hour", unit_type="inverse_time")
    db.add(unit)
    db.flush()
    stage_required_audit(
        db,
        ctx=AuditContext(actor_name=actor, source="system"),
        action=AuditAction.CREATE,
        target_type=TargetType.UNIT,
        target_id=str(unit.id),
        after={
            "symbol": unit.symbol,
            "name": unit.name,
            "unit_type": unit.unit_type,
            "base_unit_id": None,
            "conversion_factor": None,
            "conversion_offset": None,
        },
    )
    return unit, True


def _active_plan(db: Session) -> tuple[PilotCatalogueRegistration, PilotCataloguePlan]:
    control = db.execute(
        select(ActivePilotCataloguePlan).where(ActivePilotCataloguePlan.id == 1).with_for_update()
    ).scalar_one_or_none()
    registration = (
        db.get(PilotCatalogueRegistration, control.registration_id)
        if control is not None and control.registration_id is not None
        else None
    )
    if registration is None or not current_schema(registration.plan):
        raise RateActivationError("No pilot plan is active; activate a reviewed plan first")
    plan = PilotCataloguePlan.model_validate_json(json.dumps(registration.plan))
    if plan.rate_units not in (None, []) or any(metric.rate_approvals for metric in plan.metrics):
        raise RateActivationError("The active plan already carries rate approvals")
    return registration, plan


def _rate_approval(
    approval: PilotMetricApproval,
    code: str,
    *,
    concentration: Unit,
    volumetric: Unit,
    inverse_hour: Unit,
) -> RateApproval | None:
    if code in LINEAR_METRICS:
        if approval.canonical_unit_id != concentration.id:
            raise RateActivationError(f"{code} is not approved at g/L; review it by hand")
        return RateApproval(
            fit="linear",
            input_basis=SpecOutput(unit_id=concentration.id),
            output_unit_id=volumetric.id,
            rationale=LINEAR_RATIONALE.format(code=code),
        )
    if code in LOG_LINEAR_METRICS:
        return RateApproval(
            fit="log_linear",
            input_basis=SpecOutput(unit_id=approval.canonical_unit_id),
            output_unit_id=inverse_hour.id,
            rationale=LOG_RATIONALE.format(code=code),
        )
    return None


def activate_rates(
    db: Session, *, actor: str, reviewer: str, reviewed_at: datetime
) -> dict[str, object]:
    """Stage the unit, pins and plan in the caller's transaction and report the change.

    Raises RateActivationError, or PlanRegistrationError from registration, when the
    catalogue differs from the reviewed assumptions or a metric's unit evidence would go
    stale. The caller commits or rolls back.
    """
    if not actor.strip() or not reviewer.strip():
        raise RateActivationError("An operator actor and a reviewer are required")
    previous, plan = _active_plan(db)
    lock_rate_catalogue_write(db)
    fingerprints_before = unit_evidence_fingerprints(db)
    stale_before = stale_observation_count(db)
    concentration = _root_unit(db, CONCENTRATION)
    volumetric = _root_unit(db, VOLUMETRIC_RATE)
    inverse_hour, created = _inverse_hour(db, actor)

    pins = [
        RateUnitPin(output_unit_id=volumetric.id, numerator_unit_id=concentration.id),
        RateUnitPin(output_unit_id=inverse_hour.id, numerator_unit_id=None),
    ]
    current = {row.output_unit_id: row.numerator_unit_id for row in load_rate_units(db)}
    symbols = {volumetric.id: VOLUMETRIC_RATE, inverse_hour.id: INVERSE_HOUR}
    pinned = []
    for pin in pins:
        if current.get(pin.output_unit_id, "absent") != pin.numerator_unit_id:
            set_rate_unit(
                db, pin, operator=actor, rationale=PIN_RATIONALE[symbols[pin.output_unit_id]]
            )
            pinned.append(symbols[pin.output_unit_id])

    fingerprints_after = unit_evidence_fingerprints(db)
    changed = sorted(
        metric_id
        for metric_id, digest in fingerprints_before.items()
        if fingerprints_after.get(metric_id) != digest
    )
    if changed:
        raise RateActivationError(f"Unit evidence would go stale for metrics {changed}")
    stale_after = stale_observation_count(db)

    catalogue = load_bounded_catalogue(db)
    metrics, *_ = catalogue
    codes = {metric.id: metric.code for metric in metrics}
    approved: dict[str, str] = {}
    approvals = []
    for approval in plan.metrics:
        code = codes.get(approval.metric_id, "")
        rate = _rate_approval(
            approval,
            code,
            concentration=concentration,
            volumetric=volumetric,
            inverse_hour=inverse_hour,
        )
        if rate is not None:
            approval = approval.model_copy(update={"rate_approvals": [rate]})
            approved[code] = rate.fit
        approvals.append(approval)
    outputs = {
        rate.output_unit_id for approval in approvals for rate in approval.rate_approvals or ()
    }
    new_plan = PilotCataloguePlan(
        schema_version=PLAN_SCHEMA_VERSION,
        expected_catalogue_digest=catalogue_snapshot(*catalogue)["catalogue_digest"],
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        metrics=approvals,
        rate_units=[pin for pin in pins if pin.output_unit_id in outputs],
    )
    if not approved:
        raise RateActivationError("The active plan approves none of the reviewed rate metrics")
    registration, report = register_pilot_plan(db, plan=new_plan, operator=actor, activate=True)

    return {
        "inverse_hour_unit_id": str(inverse_hour.id),
        "inverse_hour_created": created,
        "pins_written": pinned,
        "rate_approvals": dict(sorted(approved.items())),
        "not_in_active_plan": sorted(set(LINEAR_METRICS + LOG_LINEAR_METRICS) - set(approved)),
        "previous_registration_id": str(previous.id),
        "registration_id": str(registration.id),
        "catalogue_digest": report["catalogue_digest"],
        "plan_digest": report["plan_digest"],
        "approved_metric_count": len(report["approved_metric_ids"]),
        "stale_observations_before": stale_before,
        "stale_observations_after": stale_after,
    }


def main() -> int:
    """Print the activation report; write it only with --apply."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True, help="Operator recorded in the audit rows")
    parser.add_argument("--reviewer", required=True, help="Reviewer recorded on the new plan")
    parser.add_argument("--apply", action="store_true", help="Commit instead of rolling back")
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    engine = create_utc_engine(database_url)
    try:
        with Session(engine) as db:
            with transaction_budget(
                db.connection(),
                timeout_ms=900_000,
                statement_timeout_ms=300_000,
                lock_timeout_ms=2_000,
            ):
                report = activate_rates(
                    db, actor=args.actor, reviewer=args.reviewer, reviewed_at=utc_now()
                )
                if args.apply:
                    db.commit()
                else:
                    db.rollback()
    finally:
        engine.dispose()
    print(json.dumps({**report, "applied": args.apply}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
