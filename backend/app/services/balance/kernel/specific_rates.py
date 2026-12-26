"""Build cumulative species formation and biomass exposure from one reactor record."""

import math
from bisect import bisect_left
from collections.abc import Collection, Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate, chain, pairwise
from operator import mul

from app.services.balance.kernel.balance import (
    MIN_BALANCE_OBSERVATIONS,
    _apply_opening,
    _opening,
)
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.reading import (
    check_call,
    exact,
    exact_linear,
    knots,
    linear,
    observations,
    trapezoid,
)
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.species import _Species
from app.services.balance.kernel.vessel import BalanceRefused, Vessel, check_span, refuse

# Dense volume and biomass on unrelated clocks give every interpolated amount its own denominator.
_MAX_DENOMINATOR_BITS = 8192


@dataclass(frozen=True, slots=True)
class SpecificRateTerms:
    """The species balance over a window and its exact rate on biomass exposure.

    ``rate`` is None where exposure does not change between the observations. ``responses``
    holds the change in the rate per g/L of each uncertain reading, by the reading's time.
    """

    balance: SpeciesBalance
    rate: Fraction | None
    responses: Mapping[float, Fraction]


@dataclass(frozen=True, slots=True)
class _RateWeights:
    """Exact least-squares weights of the observed amounts and of the transfers between them.

    A transfer counts in every later amount, so its weight is the sum of theirs. The weights
    are integers that share the factor ``scale``.
    """

    amounts: Sequence[int]
    transfers: Sequence[int]
    scale: Fraction

    def rate(
        self, amounts: Iterable[float | Fraction], transfers: Iterable[float | Fraction]
    ) -> Fraction:
        total = Fraction()
        for weight, value in chain(
            zip(self.amounts, amounts, strict=True), zip(self.transfers, transfers, strict=True)
        ):
            if value:
                total += weight * Fraction(value)
        return total * self.scale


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
        if shared.bit_length() > _MAX_DENOMINATOR_BITS:
            return _integers([float(value) for value in values])
    return [numerator * (shared // denominator) for numerator, denominator in ratios], shared


def _rate_weights(
    times: Sequence[float], biomass: Series, unrounded: Sequence[Fraction] | None
) -> _RateWeights | None:
    """Weigh the times by biomass exposure, or return None where exposure is constant.

    The weights are exact for the ``unrounded`` biomass amounts where the caller gives them.
    """
    clock = knots(times[0], times[-1], biomass.times_hours, times)
    if unrounded is None:
        hours, per_hour = _integers(clock)
        amounts, per_amount = _integers([linear(biomass, time) for time in clock])
    else:
        hours, per_hour = _integers([exact(time) for time in clock])
        amounts, per_amount = _integers(
            [exact_linear(biomass.times_hours, unrounded, time) for time in clock]
        )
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
    later = list(accumulate(reversed(deviations)))[::-1]
    return _RateWeights(deviations, later[1:], Fraction(2 * per_hour * per_amount, spread))


def _response(
    reader: _Species, reading: float, times: Sequence[float], weights: _RateWeights
) -> Fraction:
    """Return the change in the rate per g/L of one reading, through every amount it sets."""
    clock = reader.concentration.times_hours
    index = bisect_left(clock, reading)
    before, after = clock[max(0, index - 1)], clock[min(len(clock) - 1, index + 1)]
    alone = copy(reader)
    alone.concentration = Series(clock, [float(time == reading) for time in clock])
    amounts = [alone.exact_amount(t) if linear(alone.concentration, t) else 0 for t in times]
    spans = ((max(left, before), min(right, after)) for left, right in pairwise(times))
    withdrawn = [alone.withdrawn(left, right) if left < right else 0 for left, right in spans]
    return weights.rate(amounts, withdrawn)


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
    uncertain_times: Collection[float] = (),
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
                        uncertain_times = [t for t in uncertain_times if t > start]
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
        biomass_amounts, cumulative = _biomass_exposure(cells, start, end)
        if cumulative[-1] <= 0:
            return Refusal(RefusalReason.NON_POSITIVE_AMOUNT, species=biomass)
        fitted = []
        if minimum_fit_observations is not None:
            clock = knots(start, end, fit_times)
            fitted = [
                numerator.balance(left, right, (), opening if left == start else None)
                for left, right in pairwise(clock)
            ][clock.index(fit_times[0]) : clock.index(fit_times[-1])]
        balance = numerator.balance(start, end, (), opening)
        times, steps = (fit_times, fitted) if fitted else ([start, end], [balance])
        for step in (*steps, balance):
            assert step.net_formation_g is not None
            if not math.isfinite(step.net_formation_g):
                return Refusal(RefusalReason.OUT_OF_RANGE, species=species)
        # A rounded exposure gives a reading at mean exposure a weight, and a false interval.
        unrounded = (
            [cells.exact_amount(time) for time in biomass_amounts.times_hours]
            if uncertain_times
            else None
        )
        weights = _rate_weights(times, biomass_amounts, unrounded)
        if weights is None:
            return SpecificRateTerms(balance, None, {})
        amounts, transfers = [steps[0].start_amount_g], []
        for step in steps:
            assert step.end_amount_g is not None and step.withdrawn_g is not None
            amounts.append(step.end_amount_g)
            transfers.append(
                Fraction(step.withdrawn_g) + Fraction(step.removed_g) - Fraction(step.delivered_g)
            )
        responses = {time: _response(numerator, time, times, weights) for time in uncertain_times}
        return SpecificRateTerms(balance, weights.rate(amounts, transfers), responses)
    except BalanceRefused as refused:
        return refused.refusal
