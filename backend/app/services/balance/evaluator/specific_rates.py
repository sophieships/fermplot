"""Reduce the reactor's specific rate terms to scalar responses."""

import math
from dataclasses import replace
from fractions import Fraction
from sys import float_info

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
from app.schemas.balance_specs import BalanceParameters, SpecificRateCalculation
from app.schemas.retained_balance_results import ViableCellIntegrals
from app.services.balance.evaluator.results import (
    BalanceOutcome,
    BalanceReason,
    BalanceReduction,
    CensoredAssay,
    CensoredBounds,
)
from app.services.balance.kernel import (
    MIN_GROWTH_OBSERVATIONS,
    ReactorRecord,
    Refusal,
    RefusalReason,
    specific_rate_terms,
    viable_cell_exposure,
)
from app.services.scientific_methods import Outcome, ReasonCode
from app.services.unit_conversion import conversion_coefficients

_CELL_DAYS_PER_HOUR, _ = conversion_coefficients(CELL_HOURS, CELL_DAYS)
_PICOGRAMS_PER_CELL_DAY, _ = conversion_coefficients(GRAMS_PER_CELL_HOUR, PICOGRAMS_PER_CELL_DAY)
_PICOMOLES_PER_CELL_DAY, _ = conversion_coefficients(MOLES_PER_CELL_HOUR, PICOMOLES_PER_CELL_DAY)


def _rate_scale(
    unit: CellSpecificUnit | None, numerator: SpeciesIdentity | None
) -> Fraction | Refusal:
    if unit is None:
        return Fraction(1)
    if unit == "pg/cell/day":
        return _PICOGRAMS_PER_CELL_DAY
    assert numerator is not None and numerator.formula is not None
    mass = molar_mass(numerator.formula)
    if not math.isfinite(mass) or mass <= 0:
        return Refusal(RefusalReason.OUT_OF_RANGE, species="species")
    return _PICOMOLES_PER_CELL_DAY / Fraction(str(mass))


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
    calculation: SpecificRateCalculation,
    assays: tuple[CensoredAssay, ...],
    unit: CellSpecificUnit | None,
    numerator: SpeciesIdentity | None,
) -> BalanceReduction | Refusal:
    """Report the extrema once in the requested unit, preserving exact signs until then."""
    fitted = calculation.method == "specific_rate:v1"
    terms = specific_rate_terms(
        record,
        "species",
        "biomass",
        start,
        end,
        max_bracket_gap_hours=calculation.parameters.max_bracket_gap_hours,
        minimum_fit_observations=MIN_GROWTH_OBSERVATIONS if fitted else None,
        limits={assay.time_hours: assay.reporting_limit_g_per_l for assay in assays},
    )
    if isinstance(terms, Refusal):
        return terms
    rates = terms.rates
    result = BalanceReduction(
        Outcome.INCOMPATIBLE,
        None,
        terms.start_hours,
        terms.end_hours,
        opening_amount=terms.opening_amount,
        volume_correction=terms.volume_correction,
        volume_warning=terms.volume_warning,
        fitted_addition_times=rates.fitted_addition_times if rates is not None else frozenset(),
    )
    if rates is None:
        return replace(result, reason=ReasonCode.DEGENERATE_RATE_TIME)
    low, high = rates.lower, rates.upper
    consumption = calculation.parameters.direction == "consumption"
    if consumption:
        low, high = -high, -low
    if low < -float_info.max or high > float_info.max:
        return replace(result, reason=ReasonCode.NON_FINITE_VALUE)
    scale = _rate_scale(unit, numerator)
    if isinstance(scale, Refusal):
        return scale
    try:
        lower, upper = float(low * scale), float(high * scale)
    except OverflowError:
        return Refusal(RefusalReason.OUT_OF_RANGE, species="species")
    if (low and not lower) or (high and not upper):
        return Refusal(RefusalReason.OUT_OF_RANGE, species="species")
    if consumption and not rates.consumption_possible:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species="species")
    if lower == upper and (not consumption or rates.maximum_net_formation_g < 0):
        return replace(result, outcome=Outcome.VALUE, value=lower)
    contributing = tuple(
        assay
        for assay in sorted(assays, key=lambda assay: assay.time_hours)
        if assay.time_hours in rates.contributing
    )
    return replace(
        result,
        outcome=BalanceOutcome.BOUNDED,
        reason=BalanceReason.RESIDUAL_BELOW_QUANTIFICATION_LIMIT,
        bounds=CensoredBounds(lower, upper, contributing),
    )
