"""Reduce the reactor's specific rate terms to scalar responses."""

import math
from collections.abc import Collection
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
    SpecificRateTerms,
    specific_rate_terms,
    viable_cell_exposure,
)
from app.services.scientific_methods import Outcome, ReasonCode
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
    """Express a rate or its bounds in the reporting unit, refusing any outside the number range."""
    if isinstance(reduced, Refusal):
        return reduced
    value, bounds = reduced.value, reduced.bounds
    if value is not None:
        value *= scale
    if bounds is not None:
        assert bounds.lower is not None and bounds.upper is not None
        bounds = replace(bounds, lower=bounds.lower * scale, upper=bounds.upper * scale)
    rates = (value,) if bounds is None else (bounds.lower, bounds.upper)
    if any(rate is not None and not math.isfinite(rate) for rate in rates):
        return Refusal(RefusalReason.OUT_OF_RANGE, species="species")
    return replace(reduced, value=value, bounds=bounds)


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


def rate_terms(
    record: ReactorRecord,
    start: float,
    end: float,
    parameters: SpecificRateParameters,
    *,
    fitted: bool,
    uncertain_times: Collection[float] = (),
) -> SpecificRateTerms | Refusal:
    """Evaluate a fitted slope or a mean and its uncertain readings in the requested direction."""
    terms = specific_rate_terms(
        record,
        "species",
        "biomass",
        start,
        end,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
        minimum_fit_observations=MIN_GROWTH_OBSERVATIONS if fitted else None,
        uncertain_times=uncertain_times,
    )
    if isinstance(terms, Refusal) or terms.rate is None or parameters.direction == "formation":
        return terms
    return replace(
        terms,
        rate=-terms.rate,
        responses={time: -response for time, response in terms.responses.items()},
    )


def report_rate(terms: SpecificRateTerms) -> BalanceReduction:
    """Report the rate whatever its sign, or why it has no value."""
    value, outcome, reason = None, Outcome.INCOMPATIBLE, ReasonCode.DEGENERATE_RATE_TIME
    if terms.rate is not None:
        try:
            value, outcome, reason = float(terms.rate), Outcome.VALUE, None
        except OverflowError:
            reason = ReasonCode.NON_FINITE_VALUE
    balance = terms.balance
    return BalanceReduction(
        outcome,
        value,
        balance.start_hours,
        balance.end_hours,
        reason,
        opening_amount=balance.opening_amount,
        volume_correction=balance.volume_correction,
        volume_warning=balance.volume_warning,
        sample_share_warnings=balance.sample_share_warnings,
    )


def scalar_rate(
    terms: SpecificRateTerms, parameters: SpecificRateParameters
) -> BalanceReduction | Refusal:
    """Report the rate, refusing consumption that is not positive over the window or the fit."""
    result = report_rate(terms)
    if parameters.direction == "consumption":
        net = terms.balance.net_formation_g
        assert net is not None
        if net >= 0 or (result.value is not None and result.value <= 0):
            return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species="species")
    return result


def reduce_specific_rate(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters, *, fitted: bool
) -> BalanceReduction | Refusal:
    """Reduce the species ledger on integrated biomass to a mean or a fitted slope."""
    assert isinstance(parameters, SpecificRateParameters)
    terms = rate_terms(record, start, end, parameters, fitted=fitted)
    return terms if isinstance(terms, Refusal) else scalar_rate(terms, parameters)
