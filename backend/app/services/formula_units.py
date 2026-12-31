"""Check catalog identities before saving and against the same snapshot used to evaluate."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit
from app.schemas.scientific_specs import OBSERVED_METHODS, POINT_METHODS, Formula, ScientificSpecV1
from app.services.catalogue_validation import InvalidChain
from app.services.scientific_rate_units import log_chain_compatible
from app.services.timed_calculations import point_unit


def viable_sources(density: MeasurementType | None, viability: MeasurementType | None) -> bool:
    return bool(
        density is not None
        and density.species == "viable_cells"
        and viability is not None
        and viability.code == "viability_percent"
    )


def valid_declaration(db: Session, spec: ScientificSpecV1) -> bool:
    formula = spec.formula
    if formula is None:
        return True
    if formula.right:
        partner = db.get(MeasurementType, formula.right.input.metric_id)
        if partner is None or (
            formula.operation == "viable_area:v1"
            and not viable_sources(db.get(MeasurementType, spec.input.metric_id), partner)
        ):
            return False
    units = {unit.id: unit for unit in db.scalars(select(Unit))}
    kind = db.scalar(
        select(MeasurementType.quantity_kind).where(MeasurementType.id == spec.input.metric_id)
    )
    return compatible_result_unit(formula, spec.output.unit_id, units, kind)


def compatible_result_unit(
    formula: Formula, output: UUID | None, units: dict[UUID, Unit], kind: str | None
) -> bool:
    basis = units.get(formula.input_unit_id)
    target = units.get(output) if output else None
    if formula.operation == "viable_area:v1":
        other = units.get(formula.right.unit_id) if formula.right else None
        if (
            other is None
            or other.symbol != "%"
            or basis is None
            or basis.symbol not in {"cells/L", "10^6 cells/mL"}
        ):
            return False
    if formula.operation in {"area:v1", "viable_area:v1"}:
        areas = {
            "g/L": "g·h/L",
            "mM": "mM·h",
            "cells/L": "cells·day/L",
            "10^6 cells/mL": "10^6 cell day/mL",
        }
        return bool(
            basis is not None and target is not None and target.symbol == areas.get(basis.symbol)
        )
    if formula.operation in OBSERVED_METHODS:
        return bool(
            basis is not None
            and target is not None
            and target.symbol == ("1" if formula.operation == "episodes:v1" else "h")
            and target.base_unit_id is None
        )
    if (
        basis is None
        or target is None
        or basis.unit_type in {"temperature", "ph", "pH"}
        or basis.symbol in {"pH", "C", "°C"}
    ):
        return False
    try:
        if not log_chain_compatible(basis.id, units):
            return False
    except InvalidChain:
        return False
    if formula.operation in POINT_METHODS:
        return target.symbol == point_unit(formula.operation, basis.symbol)
    if formula.right and formula.right.unit_id != basis.id:
        return False
    if formula.operation in {"ratio:v1", "series_ratio:v1"}:
        return target.symbol == "1" and target.base_unit_id is None
    if formula.factor_unit == "g/L per OD":
        return (
            kind == "optical_density"
            and target.symbol == "g/L"
            and basis.symbol in {"AU", "1", "OD"}
        )
    return target.id == basis.id
