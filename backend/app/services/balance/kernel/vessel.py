"""Read a reactor's working volume, withdrawals and checked series."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from itertools import groupby, pairwise
from operator import itemgetter

from app.core.feed_rates import RateBasis
from app.core.withdrawal_kinds import SAMPLE_SHARE_WARNING
from app.services.balance.kernel.balance_results import RebuiltVolumeCorrection, SampleShareWarning
from app.services.balance.kernel.reading import (
    check_gap,
    check_number,
    dilution,
    event_pairs,
    knots,
    linear,
    segments,
    trapezoid,
    used,
)
from app.services.balance.kernel.record import (
    Density,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    OpeningContext,
    Pairs,
    ReactorRecord,
    ReconstructedVolume,
    SampleOrder,
    Series,
    VolumeReading,
    WeightOverDensity,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason


class BalanceRefused(Exception):
    """A refusal raised while reading a reactor balance input."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.reason)
        self.refusal = refusal


def refuse(
    reason: RefusalReason,
    channel: Channel | None = None,
    species: str | None = None,
    time: float | None = None,
    segment: tuple[float, float] | tuple[None, None] = (None, None),
) -> BalanceRefused:
    """Wrap a refusal with the input context that decided it."""
    return BalanceRefused(Refusal(reason, channel, species, time, *segment))


def require_inoculation(
    opening: OpeningContext | None,
    *,
    channel: Channel | None = None,
    species: str | None = None,
) -> float:
    """Return the unique timed inoculation or refuse with the recorded event count."""
    if opening is None or opening.inoculation_hours is None:
        raise BalanceRefused(
            Refusal(
                RefusalReason.INOCULATION_EVENT_MISSING,
                channel=channel,
                species=species,
                run_id=opening.run_id if opening is not None else None,
                inoculation_event_count=opening.inoculation_event_count
                if opening is not None
                else 0,
            )
        )
    return opening.inoculation_hours


def distinct[S](series: S, channel: Channel, species: str | None = None) -> S:
    """Refuse repeated times in a series and otherwise return it unchanged."""
    if isinstance(series, Series) and series.first_repeated_time is not None:
        raise refuse(RefusalReason.REPEATED_TIME, channel, species, series.first_repeated_time)
    return series


def check_span(
    series: Series, channel: Channel, species: str | None, start: float, end: float, gap: float
) -> None:
    """Require online brackets and check the width of every segment used."""
    times = series.times_hours
    for time in (start, end):
        if not times or not times[0] <= time <= times[-1]:
            raise refuse(RefusalReason.NO_ONLINE_BRACKET, channel, species, time)
    for right in segments(series, start, end):
        segment = (times[right - 1], times[right])
        if segment[1] - segment[0] > gap:
            raise refuse(RefusalReason.BRACKET_TOO_WIDE, channel, species, segment=segment)


def check_counter(
    series: Series, channel: Channel, species: str | None, start: float, end: float
) -> None:
    """Raise BalanceRefused at the first decreasing segment of a counter."""
    for right in segments(series, start, end):
        if series.values[right] < series.values[right - 1]:
            time = series.times_hours[right - 1]
            raise refuse(RefusalReason.DECREASING_COUNTER, channel, species, time)


def check_step(time: float, amount: float, channel: Channel, species: str | None = None) -> None:
    """Raise BalanceRefused if a listed sample or addition is negative."""
    if amount < 0:
        raise refuse(RefusalReason.DECREASING_COUNTER, channel, species, time)


def check_steps(pairs: Pairs, channel: Channel, species: str | None = None) -> None:
    """Refuse any negative step among the listed events."""
    for time, amount in pairs:
        check_step(time, amount, channel, species)


def online(series: Series, channel: Channel, species: str | None, time: float, gap: float) -> float:
    """Interpolate an online reading under the gap cap."""
    check_span(series, channel, species, time, time, gap)
    return linear(series, time)


def offline(
    series: Series, channel: Channel, species: str | None, time: float, ceiling: float
) -> float:
    """Interpolate an offline reading whose endpoints fit the bounds."""
    times = series.times_hours
    if not times or not times[0] <= time <= times[-1]:
        raise refuse(RefusalReason.NO_OFFLINE_BRACKET, channel, species, time)
    for index in used(series, time):
        if not 0 < series.values[index] <= ceiling:
            raise refuse(RefusalReason.OUT_OF_RANGE, channel, species, times[index])
    return linear(series, time)


def _density(density: Density, time: float) -> float:
    if isinstance(density, DensitySeries):
        return offline(density.g_per_l, Channel.DENSITY, None, time, math.inf)
    if isinstance(density, DensityValue) and not density.start_hours <= time <= density.end_hours:
        raise refuse(RefusalReason.NO_OFFLINE_BRACKET, Channel.DENSITY, None, time)
    if density.g_per_l <= 0:
        raise refuse(RefusalReason.OUT_OF_RANGE, Channel.DENSITY, None, time)
    return density.g_per_l


def _withdrawal_totals(events: Pairs) -> dict[float, float]:
    return {
        time: math.fsum(litres for _, litres in draws)
        for time, draws in groupby(sorted(events), key=itemgetter(0))
    }


class Vessel:
    """Read the working volume and withdrawals of a vessel under the gap cap."""

    def __init__(self, record: ReactorRecord, gap: float) -> None:
        form = record.volume
        if form is None:
            raise refuse(RefusalReason.NO_VOLUME_CHANNEL)
        series = form.broth_mass_g if isinstance(form, WeightOverDensity) else form.litres
        if not series.times_hours:
            raise refuse(RefusalReason.NO_VOLUME_CHANNEL)
        if isinstance(form, MeasuredVolume) and form.reading is VolumeReading.GASSED_LEVEL:
            raise refuse(RefusalReason.GASSED_LEVEL, Channel.VOLUME)
        self.gap, self.source, self.record = gap, form.source, record
        self.series = distinct(series, Channel.VOLUME)
        self.density = form.density if isinstance(form, WeightOverDensity) else None
        self.rebuilt = (
            form
            if isinstance(form, ReconstructedVolume) and form.gas_and_evaporation == "not_counted"
            else None
        )
        self.uncorrected_volume_read = False
        self.rebuilt_densities: list[Density] = []
        self.evaporation: Series | float | None = None
        self.clock: Sequence[float] = series.times_hours
        if isinstance(self.density, DensitySeries):
            density = distinct(self.density.g_per_l, Channel.DENSITY)
            self.clock = sorted({*self.clock, *density.times_hours})
        if (
            self.rebuilt is not None
            and self.rebuilt.carbon_dioxide_out_g is not None
            and self.rebuilt.oxygen_in_g is not None
        ):
            extra = [self.rebuilt.carbon_dioxide_out_g, self.rebuilt.oxygen_in_g]
            self.evaporation = self.rebuilt.evaporation
            if isinstance(self.evaporation, Series):
                readings = self.evaporation
                try:
                    distinct(readings, Channel.REMOVED)
                    if readings.times_hours:
                        first, last = readings.times_hours[0], readings.times_hours[-1]
                        check_step(first, readings.values[0], Channel.REMOVED)
                        check_counter(readings, Channel.REMOVED, None, first, last)
                except BalanceRefused:
                    self.evaporation = None
                else:
                    extra.append(readings)
            for density in (self.rebuilt.density, self.rebuilt.broth_density):
                if isinstance(density, DensitySeries):
                    try:
                        distinct(density.g_per_l, Channel.DENSITY)
                    except BalanceRefused:
                        continue
                    extra.append(density.g_per_l)
                if density is not None:
                    self.rebuilt_densities.append(density)
            self.clock = sorted(
                {*self.clock, *(time for item in extra for time in item.times_hours)}
            )
        self.sampled = distinct(record.sampled_volume_l, Channel.SAMPLED_VOLUME)

    def volume_correction(self, time: float) -> RebuiltVolumeCorrection | None:
        """Read the correction terms at this time when all their inputs are usable."""
        correction = self.correction_source(time)
        return correction[0] if correction is not None else None

    def volume_warning(self, correction: RebuiltVolumeCorrection | None) -> str | None:
        if self.uncorrected_volume_read or (self.rebuilt is not None and correction is None):
            return "rebuilt volume: gas exchange and evaporation not counted"
        return None

    def correction_source(self, time: float) -> tuple[RebuiltVolumeCorrection, Density] | None:
        """Include the selected density series so rate weights can interpolate it exactly."""
        form = self.rebuilt
        evaporation = self.evaporation
        if (
            form is None
            or form.carbon_dioxide_out_g is None
            or form.oxygen_in_g is None
            or evaporation is None
        ):
            return None
        for source in self.rebuilt_densities:
            try:
                density = _density(source, time)
            except BalanceRefused:
                continue
            break
        else:
            return None
        try:
            carbon = online(form.carbon_dioxide_out_g, Channel.REMOVED, None, time, self.gap)
            oxygen = online(form.oxygen_in_g, Channel.REMOVED, None, time, self.gap)
            evaporated = (
                online(evaporation, Channel.REMOVED, None, time, self.gap)
                if isinstance(evaporation, Series)
                else evaporation * max(0.0, time)
            )
        except BalanceRefused:
            return None
        return RebuiltVolumeCorrection(carbon, oxygen, evaporated, density), source

    def _volume_terms(self, time: float) -> tuple[float, float]:
        volume = online(self.series, Channel.VOLUME, None, time, self.gap)
        if self.density is not None:
            return volume, _density(self.density, time)
        if self.rebuilt is not None:
            correction = self.volume_correction(time)
            if correction is None:
                self.uncorrected_volume_read = True
            else:
                volume -= (
                    correction.carbon_dioxide_out_g
                    - correction.oxygen_in_g
                    + correction.evaporation_g
                ) / correction.density_g_per_l
        return volume, 1.0

    def volume_at(self, time: float, *, pre_draw_litres: float = 0.0) -> float:
        """Return positive working volume on the declared basis at this time."""
        numerator, denominator = self._volume_terms(time)
        volume = numerator / denominator
        if pre_draw_litres:
            times = self.series.times_hours
            right = bisect_left(times, time)
            if times[right] == time:
                if self.record.sample_order is SampleOrder.AFTER:
                    volume += pre_draw_litres
            else:
                volume += (
                    pre_draw_litres * (time - times[right - 1]) / (times[right] - times[right - 1])
                )
        if volume <= 0:
            raise refuse(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, time)
        return volume

    def _inverse_volume_terms(self, time: float) -> tuple[float, float]:
        numerator, denominator = self._volume_terms(time)
        if numerator <= 0:
            raise refuse(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, time=time)
        return denominator, numerator

    def integrated_volume(self, start: float, end: float, end_volume: float) -> float:
        """Integrate the recorded working volume through the supplied closing reading."""
        check_span(self.series, Channel.VOLUME, None, start, end, self.gap)
        clock = knots(start, end, self.series.times_hours)
        readings = [self.volume_at(time) for time in clock[:-1]]
        return trapezoid(Series(clock, [*readings, end_volume]))[-1]

    def sampled_litres(self, start: float, end: float) -> float | None:
        """Read the analytical sample volume, or None for an incomplete list."""
        if self.sampled is not None:
            check_span(self.sampled, Channel.SAMPLED_VOLUME, None, start, end, self.gap)
            check_counter(self.sampled, Channel.SAMPLED_VOLUME, None, start, end)
            return linear(self.sampled, end) - linear(self.sampled, start)
        if self.record.withdrawals is None:
            return None
        pairs = event_pairs(self.record.withdrawals, start, end, self.record.sample_order)
        check_steps(pairs, Channel.SAMPLED_VOLUME)
        return math.fsum(litres for _, litres in pairs)

    def withdrawn_events(
        self, start: float, end: float, *, include_samples: bool = True, pre_harvest: bool = False
    ) -> list[tuple[float, float]]:
        """Return withdrawals counted between two readings in sample order."""
        samples = (self.record.withdrawals or ()) if include_samples else ()
        harvests = self.record.harvested
        if pre_harvest:
            harvests = tuple(pair for pair in harvests if pair[0] < end)
        taken = event_pairs((*samples, *harvests), start, end, self.record.sample_order)
        check_steps(taken, Channel.SAMPLED_VOLUME)
        return taken

    def _volume_before_draw(self, time: float, total_litres: float) -> float:
        volume = self.volume_at(time)
        if self.record.sample_order is SampleOrder.AFTER:
            volume += total_litres
        return volume

    def sample_share_warnings(self, start: float, end: float) -> tuple[SampleShareWarning, ...]:
        """Return analytical draws above the threshold on the pre-draw volume."""
        order = self.record.sample_order
        samples = event_pairs(self.record.withdrawals or (), start, end, order)
        totals = {}
        if samples and order is SampleOrder.AFTER:
            totals = _withdrawal_totals(self.withdrawn_events(start, end))
        warnings = []
        for time, litres in samples:
            try:
                share = litres / self._volume_before_draw(time, totals.get(time, 0.0))
            except BalanceRefused:
                continue
            if share > SAMPLE_SHARE_WARNING:
                warnings.append(SampleShareWarning(time, share))
        return tuple(warnings)

    def dilution(self, times: Sequence[float]) -> list[float]:
        """Return the cumulative withdrawal correction at each reading."""
        sampled = self.sampled
        listed = [0.0]
        for start, end in pairwise(times):
            corrections = []
            for time, litres in _withdrawal_totals(self.withdrawn_events(start, end)).items():
                share = litres / self._volume_before_draw(time, litres)
                if share >= 1:
                    raise refuse(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, time=time)
                corrections.append(-math.log1p(-share))
            listed.append(listed[-1] + math.fsum(corrections))
        if sampled is None:
            return listed
        check_span(self.series, Channel.VOLUME, None, times[0], times[-1], self.gap)
        check_span(sampled, Channel.SAMPLED_VOLUME, None, times[0], times[-1], self.gap)
        check_counter(sampled, Channel.SAMPLED_VOLUME, None, times[0], times[-1])
        cumulative = dilution(times, sampled, self.clock, self._inverse_volume_terms)
        return [a + b for a, b in zip(listed, cumulative, strict=True)]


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
        distinct(series, channel, species)
        return online(series, channel, species, time_hours, max_bracket_gap_hours)
    except BalanceRefused as refused:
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
        distinct(rate, channel, species)
        if times:
            check_span(rate, channel, species, times[0], times[-1], max_bracket_gap_hours)
    except BalanceRefused as refused:
        return refused.refusal
    return Series(times, trapezoid(rate))


def integrate_feed_rate(
    rate: Series,
    basis: RateBasis,
    record: ReactorRecord | None,
    *,
    max_bracket_gap_hours: float,
) -> tuple[Series, float | None]:
    """Return cumulative delivery in grams or liters and the initial volume if used."""
    check_gap(max_bracket_gap_hours)
    initial_volume = None
    scaled = rate
    if basis != "vessel":
        inoculation = (
            require_inoculation(
                record.opening if record is not None else None, channel=Channel.VOLUME
            )
            if basis == "initial_volume"
            else None
        )
        volume = record.volume if record is not None else None
        vessel = Vessel(ReactorRecord(volume, {}), max_bracket_gap_hours)
        if inoculation is not None:
            initial_volume = vessel.volume_at(inoculation)
            values = [value * initial_volume for value in rate.values]
        else:
            values = [
                value * vessel.volume_at(time)
                for time, value in zip(rate.times_hours, rate.values, strict=True)
            ]
        scaled = Series(rate.times_hours, values)
    amount = cumulative_from_rate(
        scaled, max_bracket_gap_hours=max_bracket_gap_hours, channel=Channel.DELIVERED
    )
    if isinstance(amount, Refusal):
        raise BalanceRefused(amount)
    return amount, initial_volume


def density_at(density: Density, time_hours: float) -> float | Refusal:
    """Return a broth density in g/L at a time; a series is linear and never capped.

    Raises:
        ValueError: the time is not a number.
    """
    check_number(time_hours, "time_hours")
    try:
        distinct(density.g_per_l, Channel.DENSITY)
        return _density(density, time_hours)
    except BalanceRefused as refused:
        return refused.refusal
