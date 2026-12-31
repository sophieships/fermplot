"""Catalog validation and output identity for stored balance definitions."""

from collections.abc import Set
from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import BatchRefusal
from app.models.domain import MeasurementType, Unit
from app.schemas.balance_roles import SpeciesIdentity, balance_role_problems, cell_rate_unit
from app.schemas.balance_specs import (
    ScientificSpecV2,
    SpecificRateCalculation,
    spec_inputs,
)
from app.schemas.gas_specs import EXCHANGE_SPECIES
from app.schemas.retained_balance_results import balance_catalog_symbol, balance_output_identity
from app.schemas.species import UsedByCells
from app.services.experiment_design import _batch_error
from app.services.scientific_catalog import balance_unit_check, metric_identity
from app.services.scientific_outcomes import ReasonCode
from app.services.species_conversion import load_species_rows
from app.services.species_rules import composition


def balance_response_metrics(
    db: Session, spec: ScientificSpecV2, pointer: str, *, lock: bool = True
) -> dict[str, UUID]:
    """Validate the catalog metrics and lock them when pinning a definition."""
    inputs = spec_inputs(spec)
    query = (
        select(MeasurementType)
        .where(MeasurementType.id.in_({given.metric_id for given in inputs.values()}))
        .order_by(MeasurementType.id)
    )
    metrics = {
        metric.id: metric
        for metric in db.scalars(query.with_for_update(read=True) if lock else query)
    }
    paths = {
        key: f"{pointer}/{key}" if key not in spec.inputs else f"{pointer}/inputs/{key}"
        for key in inputs
    }
    for key, given in inputs.items():
        metric = metrics.get(given.metric_id)
        if metric is None:
            _batch_error(f"{paths[key]}/metric_id", "metric_unknown")
        if not metric.is_active:
            _batch_error(f"{paths[key]}/metric_id", "metric_inactive")
    identities = {mid: metric_identity(db, metric) for mid, metric in metrics.items()}
    codes = {metric.species for metric in metrics.values() if metric.species is not None}
    if spec.gas is not None and spec.calculation.method == "closure:v1":
        codes.update(EXCHANGE_SPECIES.values())
    species = balance_species_identities(db, codes)
    check_units = spec.gas is not None or bool(EXCHANGE_SPECIES.keys() & spec.inputs.keys())
    unit_check = balance_unit_check(db, metrics) if check_units else None
    if problems := balance_role_problems(spec, identities, species, unit_check=unit_check):
        raise BatchRefusal(
            "design_validation_failed",
            [
                {
                    "pointer": paths.get(key, f"{pointer}/{key}"),
                    "code": "balance_role_invalid",
                    "message": message,
                }
                for key, message in sorted(problems.items())
            ][:100],
            error_total=len(problems),
        )
    return {key: given.metric_id for key, given in inputs.items()}


def balance_species_identities(db: Session, codes: Set[str]) -> dict[str, SpeciesIdentity]:
    """Read the formula and cellular use of the species a balance names."""
    return {
        code: SpeciesIdentity(composition(row), cast(UsedByCells, row.used_by_cells))
        for code, row in load_species_rows(db, codes).items()
    }


def balance_output(db: Session, spec: ScientificSpecV2, pointer: str) -> tuple[UUID | None, bool]:
    """Resolve the catalog identity of the balance's reporting unit."""
    cell_unit = None
    if isinstance(spec.calculation, SpecificRateCalculation):
        identities = {
            given.metric_id: metric_identity(db, db.get_one(MeasurementType, given.metric_id))
            for role, given in spec.inputs.items()
            if role in ("species", "biomass")
        }
        code = identities[spec.inputs["species"].metric_id].species
        species = balance_species_identities(db, {code}) if code is not None else {}
        cell_unit = cell_rate_unit(spec, identities, species)
    symbol, basis = balance_output_identity(spec.calculation.method, cell_unit)
    if basis is not None:
        return None, True
    unit_id = db.scalar(select(Unit.id).where(Unit.symbol == balance_catalog_symbol(symbol)))
    if unit_id is None and (symbol in ("g", "cells·day", "g/(L·h)") or cell_unit is not None):
        _batch_error(f"{pointer}/calculation/method", ReasonCode.OUTPUT_UNIT_MISSING)
    return unit_id, False
