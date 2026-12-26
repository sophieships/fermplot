"""Build cumulative species formation and biomass exposure from one reactor record."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate, pairwise
from operator import mul
from sys import float_info

from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.balance.kernel.balance import (
    MIN_BALANCE_OBSERVATIONS,
    _apply_opening,
    _opening,
)
from app.services.balance.kernel.balance_results import RebuiltVolumeCorrection
from app.services.balance.kernel.rate_weights import (
    MAX_READING_DENOMINATOR_BITS,
    RateRange,
    liquid_fraction,
    rate_range,
    volume_at,
)
from app.services.balance.kernel.reading import (
    check_call,
    exact,
    exact_linear,
    knots,
    observations,
    trapezoid,
)
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.species import _Species
from app.services.balance.kernel.vessel import BalanceRefused, Vessel, check_span, refuse


@dataclass(frozen=True, slots=True)
class SpecificRateTerms:
    """The full window, its evidence and the rate, absent for a degenerate fit."""

    start_hours: float
    end_hours: float
    opening_amount: OpeningAmountEvidence | None
    volume_correction: RebuiltVolumeCorrection | None
    volume_warning: str | None
    rates: RateRange | None


def _biomass_exposure(cells: _Species, start: float, end: float) -> tuple[Series, Sequence[float]]:
    vessel = cells.vessel
    check_span(vessel.series, Channel.VOLUME, None, start, end, vessel.gap)
    clock = knots(start, end, vessel.clock, cells.concentration.times_hours)
    amounts = []
    for time in clock:
        amount = cells.amount(time)
        if not math.isfinite(amount):
            raise refuse(RefusalReason.OUT_OF_RANGE, species=cells.species, time=time)
        if amount < 0:
            raise refuse(RefusalReason.NON_POSITIVE_AMOUNT, species=cells.species, time=time)
        amounts.append(amount)
    series = Series(clock, amounts)
    cumulative = trapezoid(series)
    if not math.isfinite(cumulative[-1]):
        raise refuse(RefusalReason.OUT_OF_RANGE, species=cells.species)
    return series, cumulative


def _integers(values: Sequence[float | Fraction]) -> tuple[list[int], int]:
    """Return the values as integers over one shared denominator, rounding them if it is long."""
    ratios = [value.as_integer_ratio() for value in values]
    shared = 1
    for _, denominator in ratios:
        shared = math.lcm(shared, denominator)
        if shared.bit_length() > MAX_READING_DENOMINATOR_BITS:
            rounded = [float(value) for value in values]
            if any(value and not result for value, result in zip(values, rounded, strict=True)):
                raise refuse(RefusalReason.OUT_OF_RANGE, species="biomass")
            return _integers(rounded)
    return [numerator * (shared // denominator) for numerator, denominator in ratios], shared


def _rate_weights(
    times: Sequence[float], cells: _Species, start: float, end: float
) -> tuple[list[int], Fraction] | None:
    """Compute observation weights on the same clock for scalar and censored rates."""
    vessel = cells.vessel
    check_span(vessel.series, Channel.VOLUME, None, start, end, vessel.gap)
    biomass_times = knots(start, end, vessel.clock, cells.concentration.times_hours)
    density = cells.concentration
    biomass = []
    for t in biomass_times:
        amount = (
            exact_linear(density.times_hours, density.values, t)
            * vessel.record.cell_density_scale
            * volume_at(vessel, t)
            * liquid_fraction(cells, t)
        )
        if amount < 0:
            raise refuse(RefusalReason.NON_POSITIVE_AMOUNT, species=cells.species, time=t)
        if amount > float_info.max:
            raise refuse(RefusalReason.OUT_OF_RANGE, species=cells.species, time=t)
        biomass.append(amount)
    if not any(biomass):
        raise refuse(RefusalReason.NON_POSITIVE_AMOUNT, species=cells.species)
    clock = knots(times[0], times[-1], biomass_times, times)
    hours, per_hour = _integers([exact(time) for time in clock])
    amounts, per_amount = _integers([exact_linear(biomass_times, biomass, time) for time in clock])
    doubled_areas = (
        (a_a + a_b) * (t_b - t_a)
        for (t_a, a_a), (t_b, a_b) in pairwise(zip(hours, amounts, strict=True))
    )
    cumulative = dict(zip(clock, accumulate(doubled_areas, initial=0), strict=True))
    exposure = [cumulative[time] for time in times]
    total = sum(exposure)
    deviations = [len(times) * value - total for value in exposure]
    spread = sum(map(mul, deviations, exposure))
    if not spread:
        return None
    return deviations, Fraction(2 * per_hour * per_amount, spread)


@dataclass(frozen=True, slots=True)
class ViableCellExposure:
    """Integrated viable cell amounts and densities over their observation span."""

    start_hours: float
    end_hours: float
    cell_hours: float
    cell_hours_per_l: float


def viable_cell_exposure(
    record: ReactorRecord, start: float, end: float, *, max_bracket_gap_hours: float
) -> ViableCellExposure | Refusal:
    """Integrate viable cell amounts and concentrations over the same window."""
    check_call(start, end, max_bracket_gap_hours)
    try:
        vessel = Vessel(record, max_bracket_gap_hours)
        cells = _Species(vessel, record, "biomass", biomass=True)
        if record.final_harvest_hours is not None:
            end = min(end, record.final_harvest_hours)
        times = observations(cells.concentration.times_hours, start, end)
        if len(times) < MIN_BALANCE_OBSERVATIONS:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species="biomass")
        start, end = times[0], times[-1]
        _, cumulative = _biomass_exposure(cells, start, end)
        density = Series(times, [cells.in_broth(time) for time in times])
        integrated_density = trapezoid(density)[-1]
        if not math.isfinite(integrated_density):
            return Refusal(RefusalReason.OUT_OF_RANGE, species="biomass")
        return ViableCellExposure(start, end, cumulative[-1], integrated_density)
    except BalanceRefused as refused:
        return refused.refusal


def specific_rate_terms(
    record: ReactorRecord,
    species: str,
    biomass: str,
    start: float,
    end: float,
    *,
    max_bracket_gap_hours: float,
    minimum_fit_observations: int | None,
    limits: Mapping[float, float] | None = None,
) -> SpecificRateTerms | Refusal:
    """Evaluate the species ledger against in-vessel biomass exposure.

    The rate is the least-squares slope over the species observations, or the slope between
    the window's two ends without ``minimum_fit_observations``.
    """
    check_call(start, end, max_bracket_gap_hours)
    try:
        vessel = Vessel(record, max_bracket_gap_hours)
        numerator = _Species(vessel, record, species)
        cells = _Species(vessel, record, biomass, biomass=True)
        if record.final_harvest_hours is not None:
            end = min(end, record.final_harvest_hours)
        context = record.opening
        opening = None
        observed_times = numerator.concentration.times_hours
        species_times = observations(observed_times, start, end)
        if context is not None and (inoculation := context.inoculation_hours) is not None:
            if start <= inoculation <= end:
                opening = _opening(numerator, context, inoculation, end)
                if opening is not None:
                    start = opening.time_hours
                    species_times = observations(species_times, start, end)
                    if opening.source != "measured" and species_times:
                        _apply_opening(numerator, opening, species_times[0])
                        species_times = [start, *(t for t in species_times if t > start)]
                        limits = {t: limit for t, limit in (limits or {}).items() if t > start}
        biomass_times = observations(cells.concentration.times_hours, start, end)
        for reader, clock in ((numerator, species_times), (cells, biomass_times)):
            if len(clock) < MIN_BALANCE_OBSERVATIONS:
                return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=reader.species)
        start, end = (
            max(species_times[0], biomass_times[0]),
            min(species_times[-1], biomass_times[-1]),
        )
        if start >= end:
            return Refusal(RefusalReason.NO_SHARED_INTERVAL)
        fit_times = observations(observed_times, start, end)
        if minimum_fit_observations is not None and len(fit_times) < minimum_fit_observations:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS)
        if opening is not None and opening.time_hours != start:
            opening = None
        times = fit_times if minimum_fit_observations is not None else [start, end]
        weights = _rate_weights(times, cells, start, end)
        rates = (
            None
            if weights is None
            else rate_range(numerator, start, end, times, *weights, limits or {})
        )
        correction = vessel.volume_correction(end)
        return SpecificRateTerms(
            start, end, opening, correction, vessel.volume_warning(correction), rates
        )
    except BalanceRefused as refused:
        return refused.refusal
