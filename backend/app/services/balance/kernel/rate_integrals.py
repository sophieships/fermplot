"""Integrate recorded rates into cumulative amounts."""

from __future__ import annotations

from app.core.feed_rates import RateBasis
from app.services.balance.kernel.reading import check_gap, trapezoid
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal
from app.services.balance.kernel.vessel import (
    BalanceRefused,
    Vessel,
    check_span,
    distinct,
    require_inoculation,
)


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
