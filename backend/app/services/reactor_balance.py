"""Balance species amounts in an open reactor: net formation, yields and growth on amounts.

Time series in canonical units (g, L, h) in, a value or a closed refusal out; no database.
A fed and sampled vessel is an open system, so every quantity is computed on amounts: the
amount in the vessel is concentration times the measured working volume, net formation
removes the mass delivered and adds back the amount withdrawn in samples, a yield
compares two species over one shared interval, and growth is read from log amounts
corrected for what sampling withdrew (``docs/contracts/reactor-balance.md``).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import pairwise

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


class Channel(StrEnum):
    """The kind of input series a refusal points at."""

    VOLUME = "volume"
    SAMPLED_VOLUME = "sampled_volume"
    CONCENTRATION = "concentration"
    DELIVERED = "delivered"


def _require_number(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, not {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class Series:
    """One channel's finite readings on its own clock, times in hours and never decreasing.

    A repeated time is accepted here and refused by the call that reads it.
    """

    times_hours: Sequence[float]
    values: Sequence[float]

    def __post_init__(self) -> None:
        """Store tuples; reject non-numbers, non-finite numbers, unequal lengths and disorder."""
        times, values = tuple(self.times_hours), tuple(self.values)
        if len(times) != len(values):
            raise ValueError("a series has one value per time")
        for number in (*times, *values):
            _require_number(number, "a series reading")
            if not math.isfinite(number):
                raise ValueError("a series reading must be finite")
        if any(b < a for a, b in pairwise(times)):
            raise ValueError("series times must not decrease")
        object.__setattr__(self, "times_hours", times)
        object.__setattr__(self, "values", values)


_NO_READINGS = Series((), ())


@dataclass(frozen=True, slots=True)
class ReactorRecord:
    """Everything one run contributes to a balance, keyed by the caller's species identity.

    ``volume_l`` is the measured working volume and ``sampled_volume_l`` the cumulative
    broth withdrawn by sampling. ``delivered_g`` holds cumulative mass delivered per species;
    a species without one received nothing.
    """

    volume_l: Series | None
    concentrations_g_per_l: Mapping[str, Series]
    sampled_volume_l: Series | None = None
    delivered_g: Mapping[str, Series] = field(default_factory=dict)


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
    """One species between the first and last observation inside the requested interval.

    ``net_formation_g`` is end minus start amount, minus delivered, plus withdrawn in
    samples; consumption is negative formation.
    """

    species: str
    start_hours: float
    end_hours: float
    start_amount_g: float
    end_amount_g: float
    delivered_g: float
    withdrawn_g: float
    net_formation_g: float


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


def _distinct(series: Series, channel: Channel, species: str | None) -> Series:
    for earlier, later in pairwise(series.times_hours):
        if earlier == later:
            raise _Refused(Refusal(RefusalReason.REPEATED_TIME, channel, species, later))
    return series


def _linear(series: Series, time: float) -> float:
    times, values = series.times_hours, series.values
    right = bisect_left(times, time)
    if times[right] == time:
        return values[right]
    t_a, t_b, v_a, v_b = times[right - 1], times[right], values[right - 1], values[right]
    return v_a + (v_b - v_a) * (time - t_a) / (t_b - t_a)


def _segments(series: Series, start: float, end: float) -> range:
    """Return the index of the later reading of each segment between two bracketed times.

    A time on a reading opens no segment, so a single time uses the segment around it when
    it falls between two readings and none when it falls on one.
    """
    times = series.times_hours
    return range(bisect_right(times, start), bisect_left(times, end) + 1)


def _knots(start: float, end: float, *clocks: Sequence[float]) -> list[float]:
    inner = {
        time
        for clock in clocks
        for time in clock[bisect_right(clock, start) : bisect_left(clock, end)]
    }
    return [start, *sorted(inner), end]


class _Species:
    def __init__(self, record: ReactorRecord, species: str, max_gap: float) -> None:
        if record.volume_l is None or not record.volume_l.times_hours:
            raise _Refused(Refusal(RefusalReason.NO_VOLUME_CHANNEL))
        self.species = species
        self.max_gap = max_gap
        self.volume = _distinct(record.volume_l, Channel.VOLUME, None)
        sampled = record.sampled_volume_l
        self.sampled = (
            None if sampled is None else _distinct(sampled, Channel.SAMPLED_VOLUME, None)
        )
        self.concentration = _distinct(
            record.concentrations_g_per_l.get(species, _NO_READINGS),
            Channel.CONCENTRATION,
            species,
        )
        delivered = record.delivered_g.get(species)
        self.delivered = (
            None if delivered is None else _distinct(delivered, Channel.DELIVERED, species)
        )

    def observed(self, start: float, end: float, needed: int) -> Sequence[float]:
        times = self.concentration.times_hours
        inside = times[bisect_left(times, start) : bisect_right(times, end)]
        if len(inside) < needed:
            raise _Refused(Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=self.species))
        return inside

    def _species_of(self, channel: Channel) -> str | None:
        return self.species if channel is Channel.DELIVERED else None

    def spanned(self, series: Series, channel: Channel, start: float, end: float) -> None:
        """Refuse a time no readings bracket, or a segment between the times wider than the cap."""
        times, species = series.times_hours, self._species_of(channel)
        for time in (start, end):
            if not times or not times[0] <= time <= times[-1]:
                raise _Refused(Refusal(RefusalReason.NO_ONLINE_BRACKET, channel, species, time))
        for right in _segments(series, start, end):
            if times[right] - times[right - 1] > self.max_gap:
                raise _Refused(
                    Refusal(
                        RefusalReason.BRACKET_TOO_WIDE,
                        channel,
                        species,
                        segment_start_hours=times[right - 1],
                        segment_end_hours=times[right],
                    )
                )

    def counted(self, series: Series, channel: Channel, start: float, end: float) -> None:
        """Refuse a cumulative series that falls between two bracketed times, however little."""
        times, values, species = series.times_hours, series.values, self._species_of(channel)
        for right in _segments(series, start, end):
            if values[right] < values[right - 1]:
                time = times[right - 1]
                raise _Refused(Refusal(RefusalReason.DECREASING_COUNTER, channel, species, time))

    def online(self, series: Series, channel: Channel, time: float) -> float:
        self.spanned(series, channel, time, time)
        return _linear(series, time)

    def concentration_at(self, time: float) -> float:
        return _linear(self.concentration, time)

    def volume_at(self, time: float) -> float:
        volume = self.online(self.volume, Channel.VOLUME, time)
        if volume <= 0:
            raise _Refused(Refusal(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, time))
        return volume

    def amount(self, time: float) -> float:
        return self.concentration_at(time) * self.volume_at(time)

    def delivered_between(self, start: float, end: float) -> float:
        if self.delivered is None:
            return 0.0
        start_mass = self.online(self.delivered, Channel.DELIVERED, start)
        end_mass = self.online(self.delivered, Channel.DELIVERED, end)
        self.counted(self.delivered, Channel.DELIVERED, start, end)
        return end_mass - start_mass

    def withdrawn(self, start: float, end: float) -> float:
        """Amount withdrawn in samples between two times.

        Concentration is linear between observations and sampled volume linear between
        online readings, so the integral is exact on the merged knots of both clocks.
        """
        if self.sampled is None:
            return 0.0
        self.spanned(self.sampled, Channel.SAMPLED_VOLUME, start, end)
        self.counted(self.sampled, Channel.SAMPLED_VOLUME, start, end)
        knots = _knots(start, end, self.sampled.times_hours, self.concentration.times_hours)
        sampled = [_linear(self.sampled, t) for t in knots]
        return math.fsum(
            (self.concentration_at(t_a) + self.concentration_at(t_b)) / 2 * (s_b - s_a)
            for (t_a, s_a), (t_b, s_b) in pairwise(zip(knots, sampled, strict=True))
        )

    def dilution(self, times: Sequence[float]) -> list[float]:
        """Cumulative integral of sampled over working volume from ``times[0]`` to each time.

        Both volumes are linear between online readings, so on the merged knots of both
        clocks each piece is exactly the sampled change times ln(V1/V0) over the volume change.
        """
        if self.sampled is None:
            return [0.0] * len(times)
        self.spanned(self.volume, Channel.VOLUME, times[0], times[-1])
        self.spanned(self.sampled, Channel.SAMPLED_VOLUME, times[0], times[-1])
        self.counted(self.sampled, Channel.SAMPLED_VOLUME, times[0], times[-1])
        total, cumulative = 0.0, [0.0]
        for start, end in pairwise(times):
            knots = _knots(start, end, self.sampled.times_hours, self.volume.times_hours)
            volumes = [self.volume_at(t) for t in knots]
            sampled = [_linear(self.sampled, t) for t in knots]
            for (v_a, s_a), (v_b, s_b) in pairwise(zip(volumes, sampled, strict=True)):
                change = v_b - v_a
                total += (s_b - s_a) * (math.log1p(change / v_a) / change if change else 1 / v_a)
            cumulative.append(total)
        return cumulative

    def balance(self, start: float, end: float) -> SpeciesBalance:
        start_amount, end_amount = self.amount(start), self.amount(end)
        delivered = self.delivered_between(start, end)
        withdrawn = self.withdrawn(start, end)
        return SpeciesBalance(
            species=self.species,
            start_hours=start,
            end_hours=end,
            start_amount_g=start_amount,
            end_amount_g=end_amount,
            delivered_g=delivered,
            withdrawn_g=withdrawn,
            net_formation_g=end_amount - start_amount - delivered + withdrawn,
        )


def _check_call(start_hours: float, end_hours: float, max_bracket_gap_hours: float) -> None:
    for value, name in (
        (start_hours, "start_hours"),
        (end_hours, "end_hours"),
        (max_bracket_gap_hours, "max_bracket_gap_hours"),
    ):
        _require_number(value, name)
        if math.isnan(value):
            raise ValueError(f"{name} must not be NaN")
    if start_hours > end_hours:
        raise ValueError("start_hours must not be after end_hours")
    if max_bracket_gap_hours < 0:
        raise ValueError("max_bracket_gap_hours must not be negative")


def species_balance(
    record: ReactorRecord,
    species: str,
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> SpeciesBalance | Refusal:
    """Return one species' amounts, delivered, withdrawn and net formation over an interval.

    Each observation takes volume and delivered mass at its own time by linear
    interpolation between the two online readings around it, and the withdrawn amount
    integrates over sampled volume linear between its readings. A time without readings
    around it is refused, and so is any segment between two consecutive readings that a
    value or the integral interpolates across and that is wider than
    ``max_bracket_gap_hours``. Delivered mass or sampled volume that falls anywhere inside
    the interval is refused.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    _check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        amounts = _Species(record, species, max_bracket_gap_hours)
        observed = amounts.observed(start_hours, end_hours, MIN_BALANCE_OBSERVATIONS)
        return amounts.balance(observed[0], observed[-1])
    except _Refused as refused:
        return refused.refusal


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

    Both balances run from the first to the last time inside the request at which both
    species were observed; series that never share two observation times are refused, never
    compared over different spans. Clock alignment is as in ``species_balance``.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    _check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        product = _Species(record, formed, max_bracket_gap_hours)
        substrate = _Species(record, consumed, max_bracket_gap_hours)
        product_times = product.observed(start_hours, end_hours, MIN_BALANCE_OBSERVATIONS)
        substrate_times = substrate.observed(start_hours, end_hours, MIN_BALANCE_OBSERVATIONS)
        shared = sorted(set(product_times) & set(substrate_times))
        if len(shared) < MIN_BALANCE_OBSERVATIONS:
            raise _Refused(Refusal(RefusalReason.NO_SHARED_INTERVAL))
        formation = product.balance(shared[0], shared[-1])
        consumption = substrate.balance(shared[0], shared[-1])
    except _Refused as refused:
        return refused.refusal
    if consumption.net_formation_g >= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=consumed)
    return SpeciesYield(
        value_g_per_g=formation.net_formation_g / -consumption.net_formation_g,
        formed=formation,
        consumed=consumption,
    )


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
    amount the culture would hold had nothing been withdrawn: feed dilution does not hide
    growth and sampling does not look like death, and the slope on time is the specific
    growth rate. Observations inside the request that are not positive are left out, and
    fewer than three positive ones are refused. Delivered mass is not subtracted; a feed
    that carries the species reads as growth. Clock alignment and the sampled-volume counter
    are as in ``species_balance``.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    _check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        amounts = _Species(record, species, max_bracket_gap_hours)
        window = amounts.observed(start_hours, end_hours, MIN_GROWTH_OBSERVATIONS)
        times = [time for time in window if amounts.concentration_at(time) > 0]
        if len(times) < MIN_GROWTH_OBSERVATIONS:
            raise _Refused(Refusal(RefusalReason.NON_POSITIVE_AMOUNT, species=species))
        corrected = [
            math.log(amounts.amount(time)) + dilution
            for time, dilution in zip(times, amounts.dilution(times), strict=True)
        ]
    except _Refused as refused:
        return refused.refusal
    return Series(times, corrected)
