"""Reduce the reactor's specific rate terms to scalar responses."""

import math
from dataclasses import replace

from app.core.composition import molar_mass
from app.db.seeds.cell_units import (
    CELL_DAYS,
    CELL_HOURS,
    GRAMS_PER_CELL_HOUR,
    MOLES_PER_CELL_HOUR,
    PICOGRAMS_PER_CELL_DAY,
    PICOMOLES_PER_CELL_DAY,
)
from app.schemas.balance_roles import CellSpecificUnit, SpeciesIdentity
from app.schemas.balance_specs import BalanceParameters, SpecificRateParameters
from app.schemas.retained_balance_results import ViableCellIntegrals
from app.services.balance.evaluator.results import BalanceReduction
from app.services.balance.kernel import (
    MIN_GROWTH_OBSERVATIONS,
    ReactorRecord,
    Refusal,
    RefusalReason,
    specific_rate_terms,
    viable_cell_exposure,
)
from app.services.scientific_methods import Outcome, RateFit, ReasonCode
from app.services.unit_conversion import conversion_coefficients

_CELL_DAYS_PER_HOUR, _ = conversion_coefficients(CELL_HOURS, CELL_DAYS)
_PICOGRAMS_PER_CELL_DAY, _ = conversion_coefficients(GRAMS_PER_CELL_HOUR, PICOGRAMS_PER_CELL_DAY)
_PICOMOLES_PER_CELL_DAY, _ = conversion_coefficients(MOLES_PER_CELL_HOUR, PICOMOLES_PER_CELL_DAY)


def specific_rate_scale(unit: CellSpecificUnit | None, numerator: SpeciesIdentity | None) -> float:
    """Convert an hourly rate in grams to its reporting basis."""
    if unit is None:
        return 1.0
    if unit == "pg/cell/day":
        return float(_PICOGRAMS_PER_CELL_DAY)
    assert numerator is not None and numerator.formula is not None
    return float(_PICOMOLES_PER_CELL_DAY) / molar_mass(numerator.formula)


def convert_rate(reduced: BalanceReduction | Refusal, scale: float) -> BalanceReduction | Refusal:
    """Express a rate in its reporting unit, refusing one that leaves the number range."""
    if isinstance(reduced, Refusal) or reduced.value is None:
        return reduced
    value = reduced.value * scale
    if not math.isfinite(value):
        return Refusal(RefusalReason.OUT_OF_RANGE, species="species")
    return replace(reduced, value=value)


def reduce_viable_cell_integrals(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    """Report both amount and density integrals on a day basis."""
    exposure = viable_cell_exposure(
        record, start, end, max_bracket_gap_hours=parameters.max_bracket_gap_hours
    )
    if isinstance(exposure, Refusal):
        return exposure
    result = ViableCellIntegrals(
        ivcc_cell_days=exposure.cell_hours * float(_CELL_DAYS_PER_HOUR),
        ivcd_cell_days_per_l=exposure.cell_hours_per_l * float(_CELL_DAYS_PER_HOUR),
    )
    return BalanceReduction(
        Outcome.VALUE,
        result.ivcc_cell_days,
        exposure.start_hours,
        exposure.end_hours,
        viable_cell_integrals=result,
    )


def reduce_specific_rate(
    record: ReactorRecord,
    start: float,
    end: float,
    parameters: BalanceParameters,
    *,
    fitted: bool,
    require_positive_consumption: bool = True,
) -> BalanceReduction | Refusal:
    """Reduce the species ledger on integrated biomass to a mean or a fitted slope."""
    assert isinstance(parameters, SpecificRateParameters)
    species = "species"
    terms = specific_rate_terms(
        record,
        species,
        "biomass",
        start,
        end,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        minimum_fit_observations=MIN_GROWTH_OBSERVATIONS if fitted else None,
    )
    if isinstance(terms, Refusal):
        return terms
    direction = -1 if parameters.direction == "consumption" else 1
    check_consumption = direction < 0 and require_positive_consumption
    net = terms.formation.values
    times = terms.formation.times_hours
    if check_consumption and terms.net_formation_g >= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=species)
    reason = None
    outcome = Outcome.VALUE
    if fitted:
        fit = RateFit(logarithmic=False)
        for time, exposure, amount in zip(times, terms.exposure, net, strict=True):
            if time in terms.species_observations:
                fit.add(exposure, direction * amount)
        reduced = fit.finish()
        value, outcome, reason = reduced.value, reduced.outcome, reduced.reason
    else:
        value = direction * terms.net_formation_g / terms.exposure[-1]
    if check_consumption and value is not None and value <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=species)
    if value is not None and not math.isfinite(value):
        return BalanceReduction(
            Outcome.INCOMPATIBLE, None, times[0], times[-1], ReasonCode.NON_FINITE_VALUE
        )
    return BalanceReduction(
        outcome,
        value,
        times[0],
        times[-1],
        reason,
        opening_amount=terms.opening,
        volume_correction=terms.closing_balance.volume_correction,
        volume_warning=terms.closing_balance.volume_warning,
        sample_share_warnings=terms.closing_balance.sample_share_warnings,
    )
