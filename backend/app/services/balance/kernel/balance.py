"""Balance species amounts in an open reactor: net formation, yields and growth on amounts.

Series in canonical units (g, L, h) in, a value or a closed refusal out; no database
(``docs/scientific-methods.md#reactor-material-balances``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace

from app.core.opening_amount_rules import (
    OPENING_ASSAY_MAX_HOURS,
    OPENING_ASSAY_RULE,
    OPENING_ASSAY_VERSION,
    SUPPLIED_LATER_RULE,
    SUPPLIED_LATER_VERSION,
)
from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.balance.kernel.balance_results import (
    SpeciesBalance,
    SpeciesYield,
)
from app.services.balance.kernel.reading import (
    assay_clocks,
    check_call,
    linear,
    observations,
    shared_times,
)
from app.services.balance.kernel.record import (
    OpeningContext,
    ReactorRecord,
    Series,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.species import _Species
from app.services.balance.kernel.vessel import (
    BalanceRefused,
    Vessel,
    check_step,
    refuse,
    require_inoculation,
)

MIN_BALANCE_OBSERVATIONS = 2
MIN_GROWTH_OBSERVATIONS = 3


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
        vessel = Vessel(record, max_bracket_gap_hours)
        readers = [_Species(vessel, record, name) for name in species]
        if record.final_harvest_hours is not None:
            end_hours = min(end_hours, record.final_harvest_hours)
        clocks = assay_clocks(record, species, start_hours, end_hours)
        for name, times in clocks.items():
            if len(times) < MIN_BALANCE_OBSERVATIONS:
                return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=name)
        shared = shared_times(clocks.values())
        if len(shared) < MIN_BALANCE_OBSERVATIONS:
            return Refusal(RefusalReason.NO_SHARED_INTERVAL)
        start, end = shared[0], shared[-1]
        warnings = vessel.sample_share_warnings(start, end)
        return {reader.species: reader.balance(start, end, warnings) for reader in readers}
    except BalanceRefused as refused:
        return refused.refusal


def _first_supply(reader: _Species, inoculation: float) -> float | None:
    charges = reader.vessel.record.charges_g.get(reader.species, ())
    if any(grams > 0 for _, grams in charges):
        return None
    solution = reader.solution_delivery
    feeds = [(reader.feed, {})]
    if solution is not None:
        feeds.append((solution.grams, solution.channels))
    first = []
    for feed, channels in feeds:
        if isinstance(feed, Series):
            if not feed.times_hours or feed.times_hours[0] > inoculation or feed.values[0] != 0:
                return None
            amounts = zip(feed.times_hours[:-1], feed.times_hours[1:], feed.values[1:], strict=True)
        else:
            amounts = ((time, time, grams) for time, grams in feed or ())
        for time, read_at, grams in amounts:
            try:
                check_step(time, grams, Channel.DELIVERED, reader.species)
            except BalanceRefused as error:
                if not channels:
                    raise
                name = min(channels, key=lambda name: linear(channels[name], read_at))
                raise BalanceRefused(replace(error.refusal, solution=name)) from error
            if grams > 0:
                first.append(time)
                break
    return min(first, default=None)


def _opening(
    reader: _Species,
    context: OpeningContext,
    inoculation: float,
    end: float,
    *,
    allow_supplied_later: bool = True,
) -> OpeningAmountEvidence | None:
    species = reader.species
    declaration = context.declarations.get(species)
    origins = context.assay_origins.get(species, {})
    for time in observations(
        reader.concentration.times_hours,
        inoculation,
        min(end, inoculation + OPENING_ASSAY_MAX_HOURS),
    ):
        if time in origins:
            return OpeningAmountEvidence(
                source="measured",
                time_hours=time,
                rule_id=OPENING_ASSAY_RULE,
                rule_version=OPENING_ASSAY_VERSION,
                assay_origin=origins[time],
                distance_hours=time - inoculation,
                overridden_declaration=declaration,
            )
    if declaration is not None:
        return OpeningAmountEvidence(
            source="declared_zero", time_hours=inoculation, declaration=declaration
        )
    if allow_supplied_later and species in context.substrates:
        supply = _first_supply(reader, inoculation)
        if supply is not None and supply > inoculation:
            return OpeningAmountEvidence(
                source="supplied_later",
                time_hours=inoculation,
                rule_id=SUPPLIED_LATER_RULE,
                rule_version=SUPPLIED_LATER_VERSION,
                first_supply_hours=supply,
            )
    return None


def _formation_balance(
    record: ReactorRecord, context: OpeningContext, species: str, end: float, gap: float
) -> SpeciesBalance | Refusal:
    try:
        inoculation = require_inoculation(context, species=species)
        vessel = Vessel(record, gap)
        reader = _Species(vessel, record, species)
        if record.final_harvest_hours is not None:
            end = min(end, record.final_harvest_hours)
        opening = _opening(reader, context, inoculation, end)
        if opening is None:
            return Refusal(
                RefusalReason.OPENING_AMOUNT_MISSING, species=species, run_id=context.run_id
            )
        start = opening.time_hours
        times = observations(reader.concentration.times_hours, start, end)
        if not times or times[-1] <= start:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=species)
        _apply_opening(reader, opening, times[0])
        end = times[-1]
        return reader.balance(start, end, vessel.sample_share_warnings(start, end), opening)
    except BalanceRefused as refused:
        return refused.refusal


def _apply_opening(
    reader: _Species, opening: OpeningAmountEvidence, first_observation: float
) -> None:
    if opening.source == "measured":
        return
    start, anchor = opening.time_hours, opening.first_supply_hours
    zeros = [(start, 0.0)]
    if anchor is not None and start < anchor < first_observation:
        zeros.append((anchor, 0.0))
    reader.concentration = Series.from_points(
        [
            *zeros,
            *(
                (time, value)
                for time, value in zip(
                    reader.concentration.times_hours, reader.concentration.values, strict=True
                )
                if time > start
            ),
        ]
    )


def species_balance(
    record: ReactorRecord,
    species: str,
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> SpeciesBalance | Refusal:
    """Return one species' run formation or its terms over an observation interval.

    A run with opening context starts at its evidenced opening, through the last
    observation within the closing bound. A window balance uses both requested bounds.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    if record.opening is not None and species not in record.sorts:
        check_call(start_hours, end_hours, max_bracket_gap_hours)
        return _formation_balance(record, record.opening, species, end_hours, max_bracket_gap_hours)
    balances = species_balances(
        record, [species], start_hours, end_hours, max_bracket_gap_hours=max_bracket_gap_hours
    )
    return balances if isinstance(balances, Refusal) else balances[species]


def species_yield_terms(
    record: ReactorRecord,
    *,
    formed: str,
    consumed: str,
    start_hours: float,
    end_hours: float,
    max_bracket_gap_hours: float,
) -> tuple[SpeciesBalance, SpeciesBalance] | Refusal:
    """Return the formed and consumed species balances over their shared interval."""
    balances = species_balances(
        record,
        [formed, consumed],
        start_hours,
        end_hours,
        max_bracket_gap_hours=max_bracket_gap_hours,
    )
    if isinstance(balances, Refusal):
        return balances
    for species in (formed, consumed):
        amount = balances[species].net_formation_g
        if amount is None:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=species)
        if not math.isfinite(amount):
            return Refusal(RefusalReason.OUT_OF_RANGE, species=species)
    return balances[formed], balances[consumed]


def species_yield(
    record: ReactorRecord,
    *,
    formed: str,
    consumed: str,
    start_hours: float,
    end_hours: float,
    max_bracket_gap_hours: float,
) -> SpeciesYield | Refusal:
    """Return net formation of ``formed`` over positive net consumption of ``consumed``."""
    terms = species_yield_terms(
        record,
        formed=formed,
        consumed=consumed,
        start_hours=start_hours,
        end_hours=end_hours,
        max_bracket_gap_hours=max_bracket_gap_hours,
    )
    if isinstance(terms, Refusal):
        return terms
    made, used = terms
    formed_g, consumed_g = made.net_formation_g, used.net_formation_g
    assert formed_g is not None and consumed_g is not None
    if consumed_g >= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species=consumed)
    ratio = formed_g / -consumed_g
    if not math.isfinite(ratio):
        return Refusal(RefusalReason.OUT_OF_RANGE)
    return SpeciesYield(ratio, made, used)


def corrected_log_amounts(
    record: ReactorRecord,
    species: str,
    start_hours: float,
    end_hours: float,
    *,
    max_bracket_gap_hours: float,
) -> Series | Refusal:
    """Return ln(amount) plus the withdrawal correction at each observation.

    The integral runs from the first observation kept, so each value is the log of the
    amount the culture would hold had nothing been withdrawn, and the slope on time is the
    specific growth rate. Observations that are not positive are left out, and fewer than
    three positive ones are refused. Delivered mass is not subtracted.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    try:
        vessel = Vessel(record, max_bracket_gap_hours)
        amounts = _Species(vessel, record, species, biomass=True)
        if record.final_harvest_hours is not None:
            end_hours = min(end_hours, record.final_harvest_hours)
        window = observations(amounts.concentration.times_hours, start_hours, end_hours)
        if len(window) < MIN_GROWTH_OBSERVATIONS:
            raise refuse(RefusalReason.INSUFFICIENT_OBSERVATIONS, species=species)
        times = [time for time in window if linear(amounts.concentration, time) > 0]
        if len(times) < MIN_GROWTH_OBSERVATIONS:
            raise refuse(RefusalReason.NON_POSITIVE_AMOUNT, None, species)
        corrected = [
            math.log(amounts.amount(time)) + correction
            for time, correction in zip(times, vessel.dilution(times), strict=True)
        ]
    except BalanceRefused as refused:
        return refused.refusal
    return Series(times, corrected)
