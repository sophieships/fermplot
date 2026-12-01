"""Balance species amounts in an open reactor: net formation, yields and growth on amounts.

Series in canonical units (g, L, h) in, a value or a closed refusal out; no database
(``docs/contracts/reactor-balance.md``).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import accumulate, pairwise

from app.services.reactor_reading import (
    between,
    check_call,
    check_gap,
    check_number,
    dilution,
    knots,
    linear,
    segments,
    simpson,
    trapezoid,
    used,
)
from app.services.reactor_record import (
    Density,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    Pairs,
    ReactorRecord,
    Series,
    SpeciesSort,
    VolumeReading,
    VolumeSource,
    WeightOverDensity,
    WithdrawalSource,
)

MIN_BALANCE_OBSERVATIONS = 2
MIN_GROWTH_OBSERVATIONS = 3


class RefusalReason(StrEnum):
    """Closed stable codes for every way the balance declines to give a value."""

    NO_VOLUME_CHANNEL = "no_volume_channel"
    NO_ONLINE_BRACKET = "no_online_bracket"
    BRACKET_TOO_WIDE = "bracket_too_wide"
    INSUFFICIENT_OBSERVATIONS = "insufficient_observations"
    NO_SHARED_INTERVAL = "no_shared_interval"
    NON_POSITIVE_CONSUMPTION = "non_positive_consumption"
    NON_POSITIVE_AMOUNT = "non_positive_amount"
    NON_POSITIVE_VOLUME = "non_positive_volume"
    REPEATED_TIME = "repeated_time"
    DECREASING_COUNTER = "decreasing_counter"
    GASSED_LEVEL = "gassed_level"
    NO_OFFLINE_BRACKET = "no_offline_bracket"
    OUT_OF_RANGE = "out_of_range"
    GAS_BASIS_UNRESOLVED = "gas_basis_unresolved"
    NON_POSITIVE_OUTLET_INERT = "non_positive_outlet_inert"
    NON_POSITIVE_INPUT = "non_positive_input"
    END_MASS_NOT_INDEPENDENT = "end_mass_not_independent"


class Channel(StrEnum):
    """The kind of input series a refusal points at."""

    VOLUME = "volume"
    SAMPLED_VOLUME = "sampled_volume"
    CONCENTRATION = "concentration"
    DELIVERED = "delivered"
    REMOVED = "removed"
    LIQUID_FRACTION = "liquid_fraction"
    DENSITY = "density"


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a quantity has no value, with the input and time that decided it when known.

    A segment wider than the cap is named by the two readings that bound it in place of a
    time.
    """

    reason: RefusalReason
    channel: Channel | None = None
    species: str | None = None
    time_hours: float | None = None
    segment_start_hours: float | None = None
    segment_end_hours: float | None = None


@dataclass(frozen=True, slots=True)
class SpeciesBalance:
    """One species' terms in grams over the interval its call shares.

    Net formation is end minus start amount, minus delivered, plus withdrawn, plus removed.
    An unassayed species starts with what was delivered up to ``start_hours``; its end
    amount, withdrawn amount and net formation are unknown.
    """

    species: str
    start_hours: float
    end_hours: float
    start_amount_g: float
    end_amount_g: float | None
    delivered_g: float
    withdrawn_g: float | None
    removed_g: float
    net_formation_g: float | None
    withdrawal_source: WithdrawalSource
    volume_source: VolumeSource


@dataclass(frozen=True, slots=True)
class SpeciesYield:
    """Net formation of one species per gram of another consumed, on one shared interval."""

    value_g_per_g: float
    formed: SpeciesBalance
    consumed: SpeciesBalance


class _Refused(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.reason)
        self.refusal = refusal


def _refuse(
    reason: RefusalReason,
    channel: Channel | None = None,
    species: str | None = None,
    time: float | None = None,
    segment: tuple[float, float] | tuple[None, None] = (None, None),
) -> _Refused:
    return _Refused(Refusal(reason, channel, species, time, *segment))


def _distinct[S](series: S, channel: Channel, species: str | None = None) -> S:
    for earlier, later in pairwise(series.times_hours if isinstance(series, Series) else ()):
        if earlier == later:
            raise _refuse(RefusalReason.REPEATED_TIME, channel, species, later)
    return series


def _spanned(
    series: Series, channel: Channel, species: str | None, start: float, end: float, gap: float
) -> None:
    times = series.times_hours
    for time in (start, end):
        if not times or not times[0] <= time <= times[-1]:
            raise _refuse(RefusalReason.NO_ONLINE_BRACKET, channel, species, time)
    for right in segments(series, start, end):
        segment = (times[right - 1], times[right])
        if segment[1] - segment[0] > gap:
            raise _refuse(RefusalReason.BRACKET_TOO_WIDE, channel, species, segment=segment)


def _counted(
    series: Series, channel: Channel, species: str | None, start: float, end: float
) -> None:
    for right in segments(series, start, end):
        if series.values[right] < series.values[right - 1]:
            time = series.times_hours[right - 1]
            raise _refuse(RefusalReason.DECREASING_COUNTER, channel, species, time)


def _steps(
    pairs: Pairs, after: float, upto: float, channel: Channel, species: str | None = None
) -> list[tuple[float, float]]:
    taken = between(pairs, after, upto)
    for time, amount in taken:
        if amount < 0:
            raise _refuse(RefusalReason.DECREASING_COUNTER, channel, species, time)
    return taken


def _online(
    series: Series, channel: Channel, species: str | None, time: float, gap: float
) -> float:
    _spanned(series, channel, species, time, time, gap)
    return linear(series, time)


def _offline(
    series: Series, channel: Channel, species: str | None, time: float, ceiling: float
) -> float:
    times = series.times_hours
    if not times or not times[0] <= time <= times[-1]:
        raise _refuse(RefusalReason.NO_OFFLINE_BRACKET, channel, species, time)
    for index in used(series, time):
        if not 0 < series.values[index] <= ceiling:
            raise _refuse(RefusalReason.OUT_OF_RANGE, channel, species, times[index])
    return linear(series, time)


def _density(density: Density, time: float) -> float:
    if isinstance(density, DensitySeries):
        return _offline(density.g_per_l, Channel.DENSITY, None, time, math.inf)
    if isinstance(density, DensityValue) and not density.start_hours <= time <= density.end_hours:
        raise _refuse(RefusalReason.NO_OFFLINE_BRACKET, Channel.DENSITY, None, time)
    if density.g_per_l <= 0:
        raise _refuse(RefusalReason.OUT_OF_RANGE, Channel.DENSITY, None, time)
    return density.g_per_l


class _Vessel:
    def __init__(self, record: ReactorRecord, gap: float) -> None:
        form = record.volume
        if form is None:
            raise _refuse(RefusalReason.NO_VOLUME_CHANNEL)
        series = form.broth_mass_g if isinstance(form, WeightOverDensity) else form.litres
        if not series.times_hours:
            raise _refuse(RefusalReason.NO_VOLUME_CHANNEL)
        if isinstance(form, MeasuredVolume) and form.reading is VolumeReading.GASSED_LEVEL:
            raise _refuse(RefusalReason.GASSED_LEVEL, Channel.VOLUME)
        self.gap, self.source, self.record = gap, form.source, record
        self.series = _distinct(series, Channel.VOLUME)
        self.density = form.density if isinstance(form, WeightOverDensity) else None
        self.clock: Sequence[float] = series.times_hours
        if isinstance(self.density, DensitySeries):
            density = _distinct(self.density.g_per_l, Channel.DENSITY)
            self.clock = sorted({*self.clock, *density.times_hours})
        self.sampled = _distinct(record.sampled_volume_l, Channel.SAMPLED_VOLUME)

    def volume_at(self, time: float) -> float:
        volume = _online(self.series, Channel.VOLUME, None, time, self.gap)
        if self.density is not None:
            volume /= _density(self.density, time)
        if volume <= 0:
            raise _refuse(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, time)
        return volume

    def samples(self, start: float, end: float) -> list[tuple[float, float]]:
        return _steps(self.record.withdrawals or (), start, end, Channel.SAMPLED_VOLUME)

    def dilution(self, times: Sequence[float]) -> list[float]:
        sampled = self.sampled
        if sampled is None:
            steps = (
                math.fsum(litres / self.volume_at(time) for time, litres in self.samples(a, b))
                for a, b in pairwise(times)
            )
            return list(accumulate(steps, initial=0.0))
        _spanned(self.series, Channel.VOLUME, None, times[0], times[-1], self.gap)
        _spanned(sampled, Channel.SAMPLED_VOLUME, None, times[0], times[-1], self.gap)
        _counted(sampled, Channel.SAMPLED_VOLUME, None, times[0], times[-1])
        return dilution(times, sampled, self.clock, self.volume_at)


class _Species:
    def __init__(self, vessel: _Vessel, record: ReactorRecord, species: str) -> None:
        self.vessel, self.species, self.sort = vessel, species, record.sorts.get(species)
        concentration = record.concentrations_g_per_l.get(species, Series((), ()))
        self.concentration = _distinct(concentration, Channel.CONCENTRATION, species)
        fraction = record.liquid_fractions.get(species)
        self.fraction = _distinct(fraction, Channel.LIQUID_FRACTION, species)
        self.feed = _distinct(record.delivered_g.get(species), Channel.DELIVERED, species)
        self.removed = _distinct(record.removed_g.get(species), Channel.REMOVED, species)

    def observed(self, start: float, end: float, needed: int) -> Sequence[float]:
        times = self.concentration.times_hours
        inside = times[bisect_left(times, start) : bisect_right(times, end)]
        if len(inside) < needed:
            raise _refuse(RefusalReason.INSUFFICIENT_OBSERVATIONS, None, self.species)
        return inside

    def in_broth(self, time: float) -> float:
        concentration = linear(self.concentration, time)
        if self.fraction is None:
            return concentration
        channel = Channel.LIQUID_FRACTION
        return concentration * _offline(self.fraction, channel, self.species, time, 1.0)

    def amount(self, time: float) -> float:
        return self.vessel.volume_at(time) * self.in_broth(time)

    def delivered(self, start: float, end: float) -> tuple[float, float]:
        feed, species, gap = self.feed, self.species, self.vessel.gap
        if feed is None:
            return 0.0, 0.0
        signed = self.sort is SpeciesSort.FLOW_ONLY
        since = -math.inf if self.sort is SpeciesSort.UNASSAYED else start
        if isinstance(feed, Series):
            before = _online(feed, Channel.DELIVERED, species, start, gap)
            after = _online(feed, Channel.DELIVERED, species, end, gap)
            if not signed:
                _counted(feed, Channel.DELIVERED, species, max(since, feed.times_hours[0]), end)
            return before, after - before
        if not signed:
            _steps(feed, since, end, Channel.DELIVERED, species)
        before = math.fsum(grams for _, grams in between(feed, -math.inf, start))
        return before, math.fsum(grams for _, grams in between(feed, start, end))

    def withdrawn(self, start: float, end: float) -> float:
        """Simpson's rule, because between the merged knots each piece is a quadratic."""
        sampled = self.vessel.sampled
        if sampled is None:
            taken = self.vessel.samples(start, end)
            return math.fsum(self.in_broth(time) * litres for time, litres in taken)
        _spanned(sampled, Channel.SAMPLED_VOLUME, None, start, end, self.vessel.gap)
        _counted(sampled, Channel.SAMPLED_VOLUME, None, start, end)
        fraction = () if self.fraction is None else self.fraction.times_hours
        points = knots(start, end, sampled.times_hours, self.concentration.times_hours, fraction)
        return simpson(points, sampled, self.in_broth)

    def removed_between(self, start: float, end: float) -> float:
        if self.removed is None:
            return 0.0
        start_g, end_g = (
            _online(self.removed, Channel.REMOVED, self.species, time, self.vessel.gap)
            for time in (start, end)
        )
        return end_g - start_g

    def balance(self, start: float, end: float) -> SpeciesBalance:
        assayed = self.sort is None
        start_amount, end_amount = (self.amount(start), self.amount(end)) if assayed else (0.0, 0.0)
        before, delivered = self.delivered(start, end)
        withdrawn = self.withdrawn(start, end) if assayed else 0.0
        removed = self.removed_between(start, end)
        net = end_amount - start_amount - delivered + withdrawn + removed
        unknown = self.sort is SpeciesSort.UNASSAYED
        return SpeciesBalance(
            species=self.species,
            start_hours=start,
            end_hours=end,
            start_amount_g=before if unknown else start_amount,
            end_amount_g=None if unknown else end_amount,
            delivered_g=delivered,
            withdrawn_g=None if unknown else withdrawn,
            removed_g=removed,
            net_formation_g=None if unknown else net,
            withdrawal_source=self.vessel.record.withdrawal_source,
            volume_source=self.vessel.source,
        )


def species_balances(
    record: ReactorRecord,
    species: Sequence[str],
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> Mapping[str, SpeciesBalance] | Refusal:
    """Return each named species' terms over one shared interval, keyed by species.

    The interval runs from the first to the last time inside the request at which every
    named species with a concentration was observed. Online series are read under the gap
    cap. A delivered amount or sampled volume that falls is refused, except the delivered
    series of a flow-only species.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        vessel = _Vessel(record, max_bracket_gap_hours)
        readers = [_Species(vessel, record, name) for name in species]
        observed = [
            set(reader.observed(start_hours, end_hours, MIN_BALANCE_OBSERVATIONS))
            for reader in readers
            if reader.sort is None
        ]
        shared = sorted(set.intersection(*observed)) if observed else []
        if len(shared) < MIN_BALANCE_OBSERVATIONS:
            raise _refuse(RefusalReason.NO_SHARED_INTERVAL)
        return {reader.species: reader.balance(shared[0], shared[-1]) for reader in readers}
    except _Refused as refused:
        return refused.refusal


def species_balance(
    record: ReactorRecord,
    species: str,
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> SpeciesBalance | Refusal:
    """Return one species' terms from its first to its last observation inside the request.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    balances = species_balances(
        record, [species], start_hours, end_hours, max_bracket_gap_hours=max_bracket_gap_hours
    )
    return balances if isinstance(balances, Refusal) else balances[species]


def species_yield(
    record: ReactorRecord,
    *,
    formed: str,
    consumed: str,
    start_hours: float,
    end_hours: float,
    max_bracket_gap_hours: float,
) -> SpeciesYield | Refusal:
    """Return net formation of ``formed`` over net consumption of ``consumed``.

    Both run over the interval ``species_balances`` gives them. An unknown net formation is
    too few observations, and consumption that is not positive is refused.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    gap = max_bracket_gap_hours
    balances = species_balances(
        record, [formed, consumed], start_hours, end_hours, max_bracket_gap_hours=gap
    )
    if isinstance(balances, Refusal):
        return balances
    formed_g, consumed_g = balances[formed].net_formation_g, balances[consumed].net_formation_g
    if formed_g is None or consumed_g is None:
        unknown = formed if formed_g is None else consumed
        return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=unknown)
    if consumed_g >= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=consumed)
    return SpeciesYield(formed_g / -consumed_g, balances[formed], balances[consumed])


def corrected_log_amounts(
    record: ReactorRecord,
    species: str,
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> Series | Refusal:
    """Return ln(amount) plus the integral of sampled over working volume at each observation.

    The integral runs from the first observation kept, so each value is the log of the
    amount the culture would hold had nothing been withdrawn, and the slope on time is the
    specific growth rate. Observations that are not positive are left out, and fewer than
    three positive ones are refused. Delivered mass is not subtracted.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        vessel = _Vessel(record, max_bracket_gap_hours)
        amounts = _Species(vessel, record, species)
        window = amounts.observed(start_hours, end_hours, MIN_GROWTH_OBSERVATIONS)
        times = [time for time in window if linear(amounts.concentration, time) > 0]
        if len(times) < MIN_GROWTH_OBSERVATIONS:
            raise _refuse(RefusalReason.NON_POSITIVE_AMOUNT, None, species)
        corrected = [
            math.log(amounts.amount(time)) + correction
            for time, correction in zip(times, vessel.dilution(times), strict=True)
        ]
    except _Refused as refused:
        return refused.refusal
    return Series(times, corrected)


def online_value(
    series: Series,
    time_hours: float,
    *,
    max_bracket_gap_hours: float,
    channel: Channel,
    species: str | None = None,
) -> float | Refusal:
    """Return an online series at a time, linear between readings and under the gap cap.

    Raises:
        ValueError: the time or the gap is not a number, or the gap is negative.
    """
    check_number(time_hours, "time_hours")
    check_gap(max_bracket_gap_hours)
    try:
        _distinct(series, channel, species)
        return _online(series, channel, species, time_hours, max_bracket_gap_hours)
    except _Refused as refused:
        return refused.refusal


def cumulative_from_rate(
    rate: Series, *, max_bracket_gap_hours: float, channel: Channel, species: str | None = None
) -> Series | Refusal:
    """Return the trapezoid sum of a rate on its own times, 0 at its first, under the gap cap.

    A rate built from several series is evaluated on their merged times first.

    Raises:
        ValueError: the gap is not a number or is negative.
    """
    check_gap(max_bracket_gap_hours)
    times = rate.times_hours
    try:
        _distinct(rate, channel, species)
        if times:
            _spanned(rate, channel, species, times[0], times[-1], max_bracket_gap_hours)
    except _Refused as refused:
        return refused.refusal
    return Series(times, trapezoid(rate))


def density_at(density: Density, time_hours: float) -> float | Refusal:
    """Return a broth density in g/L at a time; a series is linear and never capped.

    Raises:
        ValueError: the time is not a number.
    """
    check_number(time_hours, "time_hours")
    try:
        _distinct(density.g_per_l, Channel.DENSITY)
        return _density(density, time_hours)
    except _Refused as refused:
        return refused.refusal
