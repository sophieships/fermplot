"""Read one species' amounts, deliveries, withdrawals and removals from a reactor record."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace
from fractions import Fraction

from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.balance.kernel.balance_results import (
    SampleShareWarning,
    SpeciesBalance,
)
from app.services.balance.kernel.reading import (
    event_pairs,
    exact_linear,
    knots,
    linear,
    simpson_steps,
)
from app.services.balance.kernel.record import (
    Pairs,
    ReactorRecord,
    Series,
    SpeciesSort,
)
from app.services.balance.kernel.refusals import Channel, RefusalReason
from app.services.balance.kernel.vessel import (
    BalanceRefused,
    Vessel,
    check_counter,
    check_span,
    check_steps,
    distinct,
    offline,
    online,
    refuse,
)


class _Species:
    def __init__(
        self, vessel: Vessel, record: ReactorRecord, species: str, *, biomass: bool = False
    ) -> None:
        self.vessel, self.species, self.sort = vessel, species, record.sorts.get(species)
        concentration = record.cell_densities_per_l.get(species) if biomass else None
        if concentration is None:
            concentration = record.concentrations_g_per_l.get(species, Series((), ()))
        self.concentration = distinct(concentration, Channel.CONCENTRATION, species)
        fraction = record.liquid_fractions.get(species)
        self.fraction = distinct(fraction, Channel.LIQUID_FRACTION, species)
        self.feed = distinct(record.delivered_g.get(species), Channel.DELIVERED, species)
        self.solution_delivery = record.solution_deliveries.get(species)
        self.removed = distinct(record.removed_g.get(species), Channel.REMOVED, species)

    def in_broth(self, time: float) -> float:
        concentration = linear(self.concentration, time)
        if self.fraction is None:
            return concentration
        channel = Channel.LIQUID_FRACTION
        return concentration * offline(self.fraction, channel, self.species, time, 1.0)

    def amount(self, time: float) -> float:
        return self.vessel.volume_at(time) * self.in_broth(time)

    def exact_amount(self, time: float) -> Fraction:
        """Return the amount unrounded at a time that ``amount`` has already accepted."""
        amount = self.vessel.exact_volume_at(time)
        for series in filter(None, (self.concentration, self.fraction)):
            amount *= exact_linear(series.times_hours, series.values, time)
        return amount

    def delivered(self, start: float, end: float) -> tuple[float, float]:
        before, during = self._delivered(self.feed, start, end)
        if (solution := self.solution_delivery) is not None:
            for name, channel in solution.channels.items():
                try:
                    distinct(channel, Channel.DELIVERED, self.species)
                    self._delivered(channel, start, end)
                except BalanceRefused as error:
                    raise BalanceRefused(replace(error.refusal, solution=name)) from error
            solution_before = linear(solution.grams, start)
            solution_during = linear(solution.grams, end) - solution_before
            before += solution_before
            during += solution_during
        return before, during

    def _delivered(
        self, feed: Series | Pairs | None, start: float, end: float
    ) -> tuple[float, float]:
        species, gap = self.species, self.vessel.gap
        if feed is None:
            return 0.0, 0.0
        signed = self.sort is SpeciesSort.FLOW_ONLY
        unassayed = self.sort is SpeciesSort.UNASSAYED
        if isinstance(feed, Series):
            before = online(feed, Channel.DELIVERED, species, start, gap)
            after = online(feed, Channel.DELIVERED, species, end, gap)
            if not signed:
                since = feed.times_hours[0] if unassayed else start
                check_counter(feed, Channel.DELIVERED, species, since, end)
            return before, after - before
        order = self.vessel.record.sample_order
        opening = event_pairs(feed, -math.inf, start, order) if unassayed else ()
        taken = event_pairs(feed, start, end, order)
        if not signed:
            check_steps(opening, Channel.DELIVERED, species)
            check_steps(taken, Channel.DELIVERED, species)
        return self._total(grams for _, grams in opening), self._total(grams for _, grams in taken)

    def _total(self, grams: Iterable[float]) -> float:
        try:
            return math.fsum(grams)
        except OverflowError as error:
            raise refuse(RefusalReason.OUT_OF_RANGE, species=self.species) from error

    def withdrawn(
        self, start: float, end: float, *, include_samples: bool = True, pre_harvest: bool = False
    ) -> float:
        """Simpson's rule, because between the merged knots each piece is a quadratic."""
        sampled = self.vessel.sampled
        taken = self.vessel.withdrawn_events(
            start, end, include_samples=include_samples, pre_harvest=pre_harvest
        )
        if taken and (first := min(time for time, _ in taken)) < self.concentration.times_hours[0]:
            raise refuse(
                RefusalReason.NO_OFFLINE_BRACKET, Channel.CONCENTRATION, self.species, first
            )
        listed = self._total(self.in_broth(time) * litres for time, litres in taken)
        if not include_samples or sampled is None:
            return listed
        if start < self.concentration.times_hours[0]:
            raise refuse(
                RefusalReason.NO_OFFLINE_BRACKET, Channel.CONCENTRATION, self.species, start
            )
        check_span(sampled, Channel.SAMPLED_VOLUME, None, start, end, self.vessel.gap)
        check_counter(sampled, Channel.SAMPLED_VOLUME, None, start, end)
        fraction = () if self.fraction is None else self.fraction.times_hours
        points = knots(start, end, sampled.times_hours, self.concentration.times_hours, fraction)
        return listed + self._total(simpson_steps(points, sampled, self.in_broth))

    def removed_between(self, start: float, end: float) -> float:
        if self.removed is None:
            return 0.0
        start_g, end_g = (
            online(self.removed, Channel.REMOVED, self.species, time, self.vessel.gap)
            for time in (start, end)
        )
        return end_g - start_g

    def balance(
        self,
        start: float,
        end: float,
        warnings: tuple[SampleShareWarning, ...],
        opening: OpeningAmountEvidence | None = None,
        *,
        harvest_volume: float | None = None,
        include_samples: bool = True,
    ) -> SpeciesBalance:
        assayed = self.sort is None
        amount_start = opening.time_hours if opening is not None else start
        start_amount = (
            self.amount(amount_start)
            if assayed and (opening is None or opening.source == "measured")
            else 0.0
        )
        end_amount = 0.0
        if assayed:
            end_amount = (
                self.amount(end) if harvest_volume is None else harvest_volume * self.in_broth(end)
            )
        before, delivered = self.delivered(amount_start, end)
        record = self.vessel.record
        charges = record.charges_g.get(self.species, ())
        check_steps(charges, Channel.DELIVERED, self.species)
        unknown = self.sort is SpeciesSort.UNASSAYED
        if unknown:
            start_amount = before + math.fsum(grams for _, grams in charges)
        withdrawn = (
            self.withdrawn(
                amount_start,
                end,
                include_samples=include_samples,
                pre_harvest=harvest_volume is not None,
            )
            if assayed
            else 0.0
        )
        removed = self.removed_between(amount_start, end)
        net = end_amount - start_amount - delivered + withdrawn + removed
        correction = self.vessel.volume_correction(end)
        return SpeciesBalance(
            species=self.species,
            start_hours=start,
            end_hours=end,
            start_amount_g=start_amount,
            end_amount_g=None if unknown else end_amount,
            delivered_g=delivered,
            withdrawn_g=None if unknown else withdrawn,
            removed_g=removed,
            net_formation_g=None if unknown else net,
            withdrawal_source=record.withdrawal_source,
            volume_source=self.vessel.source,
            sample_share_warnings=warnings,
            opening_amount=opening,
            volume_correction=correction,
            volume_warning=(
                "rebuilt volume: gas exchange and evaporation not counted"
                if self.vessel.uncorrected_volume_read
                or (self.vessel.rebuilt is not None and correction is None)
                else None
            ),
            rate_delivery_evidence=self.solution_delivery.evidence
            if self.solution_delivery
            else (),
        )
