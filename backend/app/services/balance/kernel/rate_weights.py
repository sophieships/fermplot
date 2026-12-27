"""Linear weights for a specific rate and its full-window change."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from sys import float_info

from app.services.balance.kernel.reading import (
    event_pairs,
    exact,
    exact_linear,
    knots,
)
from app.services.balance.kernel.record import Density, DensitySeries, SampleOrder, Series
from app.services.balance.kernel.refusals import Channel, RefusalReason
from app.services.balance.kernel.species import _Species
from app.services.balance.kernel.vessel import (
    Vessel,
    _density,
    check_counter,
    check_span,
    check_steps,
    offline,
    refuse,
)

# Unrelated clocks can add a denominator per segment. Only a fixed number of running
# totals need room for their product. The smaller limit applies to each stored weight.
MAX_READING_DENOMINATOR_BITS = 8192
MAX_TOTAL_DENOMINATOR_BITS = 65536


def _checked(value: Fraction, bits: int = MAX_TOTAL_DENOMINATOR_BITS) -> Fraction:
    if value.denominator.bit_length() > bits:
        raise refuse(RefusalReason.OUT_OF_RANGE, species="species")
    return value


def _at(series: Series, time: float) -> Fraction:
    return exact_linear(series.times_hours, series.values, time)


def _density_at(source: Density, time: float) -> Fraction:
    if isinstance(source, DensitySeries):
        return _at(source.g_per_l, time)
    return exact(source.g_per_l)


def volume_at(vessel: Vessel, time: float) -> Fraction:
    """Use the declared volume and its corrections before rounding any quotient."""
    check_span(vessel.series, Channel.VOLUME, None, time, time, vessel.gap)
    volume = _at(vessel.series, time)
    if vessel.density is not None:
        _density(vessel.density, time)
        volume /= _density_at(vessel.density, time)
    elif (form := vessel.rebuilt) is not None:
        correction = vessel.correction_source(time)
        if correction is None:
            vessel.uncorrected_volume_read = True
        else:
            assert form.carbon_dioxide_out_g is not None and form.oxygen_in_g is not None
            evaporation = vessel.evaporation
            assert evaporation is not None
            loss = _at(form.carbon_dioxide_out_g, time) - _at(form.oxygen_in_g, time)
            loss += (
                _at(evaporation, time)
                if isinstance(evaporation, Series)
                else exact(evaporation) * exact(max(0.0, time))
            )
            volume -= loss / _density_at(correction[1], time)
    if volume <= 0:
        raise refuse(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, time=time)
    return volume


def liquid_fraction(reader: _Species, time: float) -> Fraction:
    if reader.fraction is None:
        return Fraction(1)
    offline(reader.fraction, Channel.LIQUID_FRACTION, reader.species, time, 1.0)
    return _at(reader.fraction, time)


def _samples(
    reader: _Species, start: float, end: float, times: Sequence[float]
) -> Iterator[tuple[float, Fraction, int]]:
    """Yield each concentration multiplier and the index of the first reading it affects."""
    vessel = reader.vessel
    index = bisect_left if vessel.record.sample_order is SampleOrder.AFTER else bisect_right
    for time, litres in vessel.withdrawn_events(start, end):
        yield time, liquid_fraction(reader, time) * exact(litres), index(times, time)
    sampled = vessel.sampled
    if sampled is None:
        return
    check_span(sampled, Channel.SAMPLED_VOLUME, None, start, end, vessel.gap)
    check_counter(sampled, Channel.SAMPLED_VOLUME, None, start, end)
    fraction = () if reader.fraction is None else reader.fraction.times_hours
    points = knots(start, end, sampled.times_hours, reader.concentration.times_hours, fraction)
    readings = ((t, _at(sampled, t), liquid_fraction(reader, t)) for t in points)
    for (a, before, fa), (b, after, fb) in pairwise(readings):
        if before == after:
            continue
        # Simpson's integral of two linear factors, collected by concentration endpoint.
        sixth = (after - before) / 6
        later = bisect_right(times, a)
        yield a, sixth * (2 * fa + fb), later
        yield b, sixth * (fa + 2 * fb), later


def _transfers(
    reader: _Species, start: float, end: float, times: Sequence[float]
) -> Iterator[tuple[Fraction, int]]:
    """Yield signed changes independent of concentration, with their first affected reading."""
    order = reader.vessel.record.sample_order
    feed, removed = reader.feed, reader.removed
    check_steps(
        reader.vessel.record.charges_g.get(reader.species, ()), Channel.DELIVERED, reader.species
    )
    delivered = Fraction()
    if feed is not None and not isinstance(feed, Series):
        additions = event_pairs(feed, start, end, order)
        check_steps(additions, Channel.DELIVERED, reader.species)
        index = bisect_left if order is SampleOrder.AFTER else bisect_right
        for time, grams in additions:
            amount = exact(grams)
            delivered += amount
            yield -amount, index(times, time)
        if delivered > float_info.max:
            raise refuse(RefusalReason.OUT_OF_RANGE, species=reader.species)
        feed = None
    solution = reader.solution_delivery
    if feed is None and solution is None and removed is None:
        return
    for a, b in pairwise(knots(start, end, times)):
        later = bisect_right(times, a)
        added = Fraction()
        if isinstance(feed, Series):
            reader._delivered(feed, a, b)
            added += _at(feed, b) - _at(feed, a)
        if solution is not None:
            reader.check_solution_channels(a, b)
            added += _at(solution.grams, b) - _at(solution.grams, a)
        delivered = _checked(delivered + added)
        if delivered > float_info.max:
            raise refuse(RefusalReason.OUT_OF_RANGE, species=reader.species)
        yield -added, later
        if removed is not None:
            reader.removed_between(a, b)
            yield _at(removed, b) - _at(removed, a), later


@dataclass(frozen=True, slots=True)
class RateRange:
    """Full-window maximum and slope extrema in the formation direction."""

    maximum_net_formation_g: Fraction
    lower: Fraction
    upper: Fraction
    contributing: frozenset[float]
    consumption_possible: bool
    fitted_addition_times: frozenset[float]


def _jointly_positive(
    rate: Fraction, total: Fraction, effects: Iterable[tuple[Fraction, Fraction, float]]
) -> bool:
    """Test strict joint positivity from the two positive independent maxima.

    Each effect gives a reading's two coefficients and its limit. At maximum rate,
    only readings with opposing effects can reduce the best attainable total.
    """
    moves = []
    for slope, amount, limit in effects:
        if not slope or not amount or (slope < 0) == (amount < 0):
            continue
        width = exact(limit)
        gain = abs(amount) * width
        total = _checked(total - gain)
        moves.append((abs(slope) * width, gain))
    if total < 0:
        # Taking the least rate loss per unit of total first maximizes the rate at zero total.
        moves.sort(key=lambda move: move[0] / move[1])
        for loss, gain in moves:
            if gain >= -total:
                # A positive rate here permits a further move into positive total by continuity.
                return rate * gain > -total * loss
            rate = _checked(rate - loss)
            if rate <= 0:
                return False
            total = _checked(total + gain)
    return True


def _shares(
    clock: Sequence[float], time: float, factor: Fraction
) -> Iterator[tuple[int, Fraction]]:
    right = bisect_left(clock, time)
    if clock[right] != time:
        a, b = exact(clock[right - 1]), exact(clock[right])
        left = factor * (b - exact(time)) / (b - a)
        yield right - 1, left
        factor -= left
    yield right, factor


def _check_amount(lower: Fraction, upper: Fraction, species: str) -> None:
    if lower < -float_info.max or upper > float_info.max:
        raise refuse(RefusalReason.OUT_OF_RANGE, species=species)


def rate_range(
    reader: _Species,
    start: float,
    end: float,
    times: Sequence[float],
    deviations: Sequence[int],
    scale: Fraction,
    limits: Mapping[float, float],
) -> RateRange:
    """Accumulate each reading's weight once, including every use in a withdrawal."""
    concentrations = reader.concentration
    clock = concentrations.times_hours
    values = concentrations.values
    coefficients: dict[int, Fraction] = defaultdict(Fraction)
    net_coefficients: dict[int, Fraction] = defaultdict(Fraction)

    def add(
        time: float, factor: Fraction, weight: int, net_weight: int
    ) -> tuple[Fraction, Fraction]:
        amount = Fraction()
        span = Fraction()
        for i, share in _shares(clock, time, factor):
            if weight:
                coefficients[i] = _checked(
                    coefficients[i] + weight * share, MAX_READING_DENOMINATOR_BITS
                )
            if clock[i] in limits:
                span += share * exact(limits[clock[i]])
                if net_weight:
                    net_coefficients[i] = _checked(
                        net_coefficients[i] + net_weight * share, MAX_READING_DENOMINATOR_BITS
                    )
            else:
                amount += share * exact(values[i])
        return amount, amount + span

    def extrema(base: Fraction, weights: Mapping[int, Fraction]) -> tuple[Fraction, Fraction]:
        negative = positive = Fraction()
        for i, weight in weights.items():
            if not weight:
                continue
            if clock[i] in limits:
                delta = weight * exact(limits[clock[i]])
                if delta < 0:
                    negative = _checked(negative + delta)
                else:
                    positive = _checked(positive + delta)
            else:
                base = _checked(base + weight * exact(values[i]))
        return _checked(base + negative), _checked(base + positive)

    amounts = dict(zip(times, deviations, strict=True))
    net = Fraction()
    for t in knots(start, end, times):
        sign = int(t == end) - int(t == start)
        factor = volume_at(reader.vessel, t) * liquid_fraction(reader, t)
        low, high = add(t, factor, amounts.get(t, 0), sign)
        _check_amount(low, high, reader.species)
        net += sign * low
    # A transfer counts in every later amount. Outside the fitted span their weights sum to zero.
    later = [0] * (len(times) + 1)
    for i in reversed(range(len(times))):
        later[i] = later[i + 1] + deviations[i]
    # Withdrawal weights are nonnegative. The same upper assignment maximizes every term.
    withdrawn = maximum_withdrawn = Fraction()
    for t, factor, i in _samples(reader, start, end, times):
        low, high = add(t, factor, later[i], 1)
        withdrawn = _checked(withdrawn + low)
        maximum_withdrawn = _checked(maximum_withdrawn + high)
    _check_amount(withdrawn, maximum_withdrawn, reader.species)
    net = _checked(net + withdrawn)
    base = Fraction()
    for change, i in _transfers(reader, start, end, times):
        net = _checked(net + change)
        base = _checked(base + later[i] * change)
    minimum_net, maximum_net = extrema(net, net_coefficients)
    _check_amount(minimum_net, maximum_net, reader.species)
    lower, upper = extrema(base, coefficients)
    contributing = frozenset(
        clock[i] for i, weight in coefficients.items() if weight and clock[i] in limits
    )
    possible = lower < 0 and minimum_net < 0
    if possible and maximum_net >= 0:
        contributing = contributing.union(
            clock[i] for i, weight in net_coefficients.items() if weight
        )
        # If either form is everywhere nonpositive, mixing its minimizer with the
        # other's minimizer can make both strictly negative.
        if maximum_net > 0 and upper > 0:
            shared = (
                (coefficients[i], weight, limits[clock[i]])
                for i, weight in net_coefficients.items()
                if i in coefficients
            )
            possible = _jointly_positive(-lower, -minimum_net, shared)
    # Moving an addition across its coincident reading changes only that reading's
    # cumulative amount. A reading at mean exposure has zero slope weight.
    feed = reader.feed
    fitted_additions = (
        frozenset(t for t, grams in feed if start < t < end and grams and amounts.get(t, 0))
        if feed is not None and not isinstance(feed, Series)
        else frozenset()
    )
    return RateRange(
        maximum_net, lower * scale, upper * scale, contributing, possible, fitted_additions
    )
