"""Product formation per working volume and elapsed time to harvest."""

from bisect import bisect_right
from dataclasses import replace
from fractions import Fraction
from math import fsum, isfinite

from app.schemas.balance_specs import ProductivityParameters
from app.services.balance.kernel.balance import _apply_opening, _opening
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.record import ReactorRecord, Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.species import _Species
from app.services.balance.kernel.vessel import (
    BalanceRefused,
    Vessel,
    check_steps,
    require_inoculation,
)


def productivity_balance(
    record: ReactorRecord,
    start: float,
    end: float,
    parameters: ProductivityParameters,
    *,
    first_harvest_reading: Fraction,
    liquid_fraction: float | None = None,
) -> tuple[SpeciesBalance, float, float | None] | Refusal | None:
    """Return the product balance, volume-time denominator and analytical sample share."""
    (species,) = record.concentrations_g_per_l
    context = record.opening
    try:
        inoculation = require_inoculation(context, species=species)
        assert context is not None
        if parameters.variant != "production_phase":
            start = inoculation
        if not inoculation <= start < end:
            return Refusal(RefusalReason.NO_SHARED_INTERVAL, species=species)
        if liquid_fraction is not None:
            record = replace(
                record,
                liquid_fractions={species: Series((inoculation, end), (liquid_fraction,) * 2)},
            )
        harvest = tuple(pair for pair in record.harvested if pair[0] == end)
        check_steps(harvest, Channel.SAMPLED_VOLUME)
        final_draw = fsum(litres for _, litres in harvest)
        if record.final_harvest_hours != end or final_draw <= 0:
            return Refusal(RefusalReason.FINAL_HARVEST_WITHDRAWAL_MISSING, time_hours=end)

        vessel = Vessel(record, parameters.max_bracket_gap_hours)
        reader = _Species(vessel, record, species)
        times, values = reader.concentration.times_hours, reader.concentration.values
        stop = bisect_right(times, end)
        if not stop or times[stop - 1] < first_harvest_reading:
            return None

        opening = None
        if parameters.variant != "production_phase":
            opening = _opening(reader, context, inoculation, end, allow_supplied_later=False)
            if opening is None:
                return Refusal(
                    RefusalReason.OPENING_AMOUNT_MISSING, species=species, run_id=context.run_id
                )
            if opening.time_hours >= end:
                return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=species)
        elif not times[0] <= start <= times[stop - 1]:
            return Refusal(RefusalReason.NO_OFFLINE_BRACKET, Channel.CONCENTRATION, species, start)

        if times[stop - 1] == end:
            reader.concentration = Series(times[:stop], values[:stop])
        else:
            reader.concentration = Series((*times[:stop], end), (*values[:stop], values[stop - 1]))
        if opening is not None:
            _apply_opening(reader, opening, times[0])

        closing_draw = (end, final_draw)
        closing_volume = vessel.volume_at(end, closing_draw=closing_draw)
        culture_average = parameters.variant == "culture_average"
        denominator = (
            vessel.integrated_volume(start, end, closing_draw=closing_draw)
            if culture_average
            else closing_volume * (end - start + (parameters.turnaround_hours or 0.0))
        )
        sampled = vessel.sampled_litres(inoculation, end)
        if culture_average and sampled is None:
            return Refusal(RefusalReason.ANALYTICAL_WITHDRAWAL_MISSING, Channel.SAMPLED_VOLUME)
        sample_share = sampled / closing_volume if sampled is not None else None
        if (
            not isfinite(denominator)
            or denominator <= 0
            or (sample_share is not None and not isfinite(sample_share))
        ):
            return Refusal(RefusalReason.OUT_OF_RANGE, species=species)
        balance = reader.balance(
            start,
            end,
            vessel.sample_share_warnings(start, end),
            opening,
            closing_draw=closing_draw,
            include_samples=culture_average,
        )
        return balance, denominator, sample_share
    except BalanceRefused as error:
        return error.refusal
