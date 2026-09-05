"""Inspect and validate an explicitly reviewed pilot catalogue without changing data."""

import argparse
import json
import os
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.transaction_budget import transaction_budget
from app.models.domain import MeasurementType, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot, validate_pilot_catalogue


def main() -> int:
    """Print a coherent catalogue snapshot or the result of checking a supplied approval."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, help="Reviewed JSON approval to validate")
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if not database_url:
        parser.error("MIGRATION_DATABASE_URL is required")
    plan = PilotCataloguePlan.model_validate_json(args.plan.read_text()) if args.plan else None
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            connection = connection.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            with Session(bind=connection, autoflush=False) as db:
                with transaction_budget(
                    db.connection(), timeout_ms=10_000,
                    statement_timeout_ms=5_000, lock_timeout_ms=250,
                ):
                    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.id)).all()
                    units = db.scalars(select(Unit).order_by(Unit.id)).all()
                    aliases = db.scalars(select(UnitAlias).order_by(UnitAlias.id)).all()
                    report = (
                        validate_pilot_catalogue(plan, metrics, units, aliases)
                        if plan is not None
                        else catalogue_snapshot(metrics, units, aliases)
                    )
                    db.commit()
        print(json.dumps(report, indent=2, sort_keys=True, default=str, allow_nan=False))
        return 1 if plan is not None and not report["ready"] else 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
