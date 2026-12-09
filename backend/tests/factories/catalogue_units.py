"""Committed catalogue units and the observable state a unit edit may change."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update

from app.db.adopt_canonical_units import CanonicalUnitPlan
from app.db.database import SessionLocal
from app.models.domain import AuditLog, ScientificRateUnit, Unit


def read_canonical_unit_plan(path: Path) -> CanonicalUnitPlan:
    """Read a reviewed canonical unit plan for a test catalogue."""
    return CanonicalUnitPlan.model_validate_json(path.read_text())


def create_unit(
    symbol: str,
    *,
    unit_type: str = "edit_test",
    base: UUID | None = None,
    factor: Fraction | None = None,
) -> UUID:
    """Commit one unit and return its id."""
    with SessionLocal() as db:
        unit = Unit(id=uuid4(), symbol=symbol, name=symbol, unit_type=unit_type, base_unit_id=base)
        unit.set_conversion_factor(factor)
        db.add(unit)
        db.commit()
        return unit.id


def set_base(unit_id: UUID, base: UUID | None) -> None:
    """Point a unit at a base unit in SQL, bypassing the route's chain checks."""
    with SessionLocal() as db:
        db.execute(update(Unit).where(Unit.id == unit_id).values(base_unit_id=base))
        db.commit()


def add_rate_output(unit_id: UUID) -> None:
    """Commit a reviewed inverse-hour rate relation whose output is ``unit_id``."""
    with SessionLocal() as db:
        db.add(ScientificRateUnit(output_unit_id=unit_id, numerator_unit_id=None))
        db.commit()


@dataclass(frozen=True)
class UnitState:
    """The unit's conversion columns, its unit audit rows and the catalogue epoch."""

    columns: tuple
    updated_at: datetime
    audit_rows: int
    epoch: int


def unit_state(unit_id: UUID) -> UnitState:
    """Read the committed state a unit edit may change."""
    with SessionLocal() as db:
        unit = db.get_one(Unit, unit_id)
        return UnitState(
            columns=(
                unit.base_unit_id,
                unit.conversion_factor_numerator,
                unit.conversion_factor_denominator,
                unit.conversion_offset_numerator,
                unit.conversion_offset_denominator,
            ),
            updated_at=unit.updated_at,
            audit_rows=db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.target_type == "unit", AuditLog.target_id == str(unit_id))
            ),
            epoch=db.scalar(text("SELECT revision FROM scientific_catalog_epoch WHERE id = 1")),
        )
