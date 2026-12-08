"""Inspect, validate, register or activate an explicitly reviewed pilot catalogue plan."""

import argparse
import json
import os
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.db.engines import create_utc_engine
from app.db.transaction_budget import transaction_budget
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import (
    MAX_CATALOGUE_BYTES,
    catalogue_snapshot,
    load_bounded_catalogue,
    validate_pilot_catalogue,
)
from app.services.pilot_catalogue_plans import PlanRegistrationError, register_pilot_plan
from app.services.scientific_rate_units import load_rate_units


def _inspect(engine: Engine, plan: PilotCataloguePlan | None) -> dict[str, object]:
    with engine.connect() as connection:
        connection = connection.execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        )
        with Session(bind=connection, autoflush=False) as db:
            with transaction_budget(
                db.connection(),
                timeout_ms=10_000,
                statement_timeout_ms=5_000,
                lock_timeout_ms=250,
            ):
                catalogue = load_bounded_catalogue(db)
                report = (
                    validate_pilot_catalogue(plan, *catalogue, rate_units=load_rate_units(db))
                    if plan is not None
                    else catalogue_snapshot(*catalogue)
                )
                db.commit()
    return report


def _register(
    engine: Engine, plan: PilotCataloguePlan, *, actor: str, activate: bool
) -> dict[str, object]:
    with Session(engine) as db:
        with transaction_budget(
            db.connection(), timeout_ms=15_000, statement_timeout_ms=5_000, lock_timeout_ms=2_000
        ):
            try:
                registration, report = register_pilot_plan(
                    db, plan=plan, operator=actor, activate=activate
                )
            except PlanRegistrationError as exc:
                db.rollback()
                return {**exc.report, "registered": False, "activated": False}
            db.commit()
            return {
                **report,
                "registered": True,
                "registration_id": str(registration.id),
                "activated": activate,
            }


def _read_plan(path: Path) -> PilotCataloguePlan:
    with path.open("rb") as source:
        content = source.read(MAX_CATALOGUE_BYTES + 1)
    if len(content) > MAX_CATALOGUE_BYTES:
        raise ValueError(f"pilot plan exceeds {MAX_CATALOGUE_BYTES} bytes")
    return PilotCataloguePlan.model_validate_json(content)


def main() -> int:
    """Print a catalogue snapshot, a validation report, or the outcome of a registration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, help="Reviewed JSON approval to validate")
    parser.add_argument(
        "--register", action="store_true", help="Register the validated plan durably"
    )
    parser.add_argument(
        "--activate",
        action="store_true",
        help="Register and make the plan the active admission plan",
    )
    parser.add_argument("--actor", help="Operator identity recorded in the strict audit row")
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    writing = args.register or args.activate
    if writing and (args.plan is None or not args.actor):
        parser.error("--register and --activate require --plan and --actor")
    try:
        plan = _read_plan(args.plan) if args.plan else None
    except ValidationError as exc:
        issues = [
            {
                "code": error["type"],
                "reference": ".".join(map(str, error["loc"])),
                "detail": error["msg"],
            }
            for error in exc.errors()
        ]
        print(
            json.dumps(
                {"ready": False, "registered": False, "activated": False, "issues": issues},
                indent=2,
                sort_keys=True,
                default=str,
            )
        )
        return 1
    engine = create_utc_engine(database_url)
    try:
        if writing:
            if plan is None:
                raise ValueError("Missing pilot catalogue plan for registration")
            report = _register(engine, plan, actor=args.actor, activate=args.activate)
        else:
            report = _inspect(engine, plan)
    finally:
        engine.dispose()
    report.pop("definitions", None) if writing else None
    print(json.dumps(report, indent=2, sort_keys=True, default=str, allow_nan=False))
    return 1 if plan is not None and not report["ready"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
