"""Build cumulative species formation and biomass exposure from one reactor record."""

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import accumulate, pairwise

from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.balance.kernel.balance import (
    MIN_BALANCE_OBSERVATIONS,
    _apply_opening,
    _opening,
    _Species,
)
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.reading import (
    check_call,
    knots,
    linear,
    observations,
    trapezoid,
    trapezoid_step,
)
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.vessel import BalanceRefused, Vessel, check_span, refuse


@dataclass(frozen=True, slots=True)
class SpecificRateTerms:
    """Paired cumulative exposure and species formation on their common observation span."""

    formation: Series
    net_formation_g: float
    exposure: tuple[float, ...]
    species_observations: frozenset[float]
    opening: OpeningAmountEvidence | None
    closing_balance: SpeciesBalance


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


def _exposure_at(
    times: Sequence[float], amounts: Series, cumulative: Sequence[float]
) -> tuple[float, ...]:
    exposure = []
    clock = amounts.times_hours
    for time in times:
        left = bisect_right(clock, time) - 1
        exposure.append(
            cumulative[left]
            + trapezoid_step(time - clock[left], amounts.values[left], linear(amounts, time))
        )
    return tuple(exposure)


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
) -> SpecificRateTerms | Refusal:
    """Evaluate the cumulative species ledger and in-vessel biomass exposure."""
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
        fit_times = frozenset(observations(observed_times, start, end))
        if minimum_fit_observations is not None and len(fit_times) < minimum_fit_observations:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS)
        times = knots(start, end, species_times, biomass_times)
        if opening is not None and opening.time_hours != start:
            opening = None
        biomass_amounts, cumulative = _biomass_exposure(cells, start, end)
        if cumulative[-1] <= 0:
            return Refusal(RefusalReason.NON_POSITIVE_AMOUNT, species=biomass)
        exposure = _exposure_at(times, biomass_amounts, cumulative)
        steps = []
        balance = None
        for left, right in pairwise(times):
            balance = numerator.balance(left, right, (), opening if left == start else None)
            assert balance.net_formation_g is not None
            steps.append(balance.net_formation_g)
        # The summed steps read every interior assay twice, and rounding keeps the two from
        # cancelling. The window's own balance reads only the assays its answer depends on.
        net = numerator.balance(start, end, (), opening).net_formation_g
        assert net is not None
    except BalanceRefused as refused:
        return refused.refusal
    amounts = tuple(accumulate(steps, initial=0.0))
    if not all(map(math.isfinite, (*amounts, net))):
        return Refusal(RefusalReason.OUT_OF_RANGE, species=species)
    assert balance is not None
    return SpecificRateTerms(Series(times, amounts), net, exposure, fit_times, opening, balance)
