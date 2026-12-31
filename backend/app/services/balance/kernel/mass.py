"""Close a vessel's broth mass: the mass calculated from its streams against the scale.

Series in canonical units (g, L, h) in, a value or a closed refusal out; no database
(``docs/contracts/reactor-closure.md``, "Mass").
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from itertools import pairwise

from app.services.balance.kernel.elements import CARBON_DIOXIDE, OXYGEN, Coverage
from app.services.balance.kernel.reading import (
    check_call,
    event_in_window,
    event_pairs,
    knots,
    simpson,
)
from app.services.balance.kernel.record import (
    Density,
    DensitySeries,
    MeasuredVolume,
    Pairs,
    ReactorRecord,
    SampleOrder,
    Series,
    VolumeReading,
    VolumeSource,
    WeightOverDensity,
    WithdrawalSource,
    WorkingVolume,
)
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.vessel import (
    BalanceRefused,
    check_counter,
    check_step,
    density_at,
    online_value,
)

_GAS_CHANNELS = {OXYGEN: Channel.DELIVERED, CARBON_DIOXIDE: Channel.REMOVED}


@dataclass(frozen=True, slots=True)
class MassClosure:
    """A vessel's broth mass closure over one interval, with every term in grams.

    ``delivered_g`` holds each solution's mass delivered over the interval. A gas term is
    ``None`` when it is missing; the calculated end mass then leaves it out and
    ``missing_terms`` names it.
    """

    start_hours: float
    end_hours: float
    start_mass_g: float
    delivered_g: Mapping[str, float]
    net_oxygen_uptake_g: float | None
    net_carbon_dioxide_release_g: float | None
    sampled_g: float
    removed_g: float
    measured_end_mass_g: float
    withdrawal_source: WithdrawalSource
    volume_source: VolumeSource
    missing_outflow_terms: tuple[str, ...] = ()
    calculated_end_mass_g: float = field(init=False)
    closure: float = field(init=False)
    unaccounted_g: float = field(init=False)
    coverage: Coverage = field(init=False)
    missing_terms: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        """Derive the ratio, signed unaccounted mass and coverage from the ledger."""
        uptake, release = self.net_oxygen_uptake_g, self.net_carbon_dioxide_release_g
        calculated = math.fsum(
            [
                self.start_mass_g,
                *self.delivered_g.values(),
                uptake or 0.0,
                -(release or 0.0),
                -self.sampled_g,
                -self.removed_g,
            ]
        )
        object.__setattr__(self, "calculated_end_mass_g", calculated)
        object.__setattr__(self, "closure", self.calculated_end_mass_g / self.measured_end_mass_g)
        object.__setattr__(
            self, "unaccounted_g", self.calculated_end_mass_g - self.measured_end_mass_g
        )
        object.__setattr__(
            self,
            "missing_terms",
            tuple(
                name
                for name, grams in ((OXYGEN, uptake), (CARBON_DIOXIDE, release))
                if grams is None
            )
            + self.missing_outflow_terms,
        )
        object.__setattr__(
            self, "coverage", Coverage.PARTIAL if self.missing_terms else Coverage.COMPLETE
        )


def _read(value: float | Refusal) -> float:
    if isinstance(value, Refusal):
        raise BalanceRefused(value)
    return value


class _Reader:
    def __init__(self, gap: float) -> None:
        self.gap = gap

    def online(self, series: Series, time: float, channel: Channel, name: str | None) -> float:
        return _read(
            online_value(
                series, time, max_bracket_gap_hours=self.gap, channel=channel, species=name
            )
        )

    def change(
        self, series: Series, start: float, end: float, channel: Channel, name: str | None = None
    ) -> float:
        return self.online(series, end, channel, name) - self.online(series, start, channel, name)

    def counted(
        self, series: Series, start: float, end: float, channel: Channel, name: str | None = None
    ) -> float:
        change = self.change(series, start, end, channel, name)
        check_counter(series, channel, name, start, end)
        return change


def _mass(
    volume: MeasuredVolume | WeightOverDensity, density: Density, time: float, reader: _Reader
) -> float:
    if isinstance(volume, WeightOverDensity):
        mass = reader.online(volume.broth_mass_g, time, Channel.VOLUME, None)
    else:
        litres = reader.online(volume.litres, time, Channel.VOLUME, None)
        mass = litres * _read(density_at(density, time))
    if mass <= 0:
        raise BalanceRefused(Refusal(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, time))
    return mass


def _sampled(
    record: ReactorRecord, density: Density, start: float, end: float, reader: _Reader
) -> tuple[float, bool]:
    listed = []
    for time, litres in event_pairs(record.withdrawals or (), start, end, record.sample_order):
        check_step(time, litres, Channel.SAMPLED_VOLUME)
        listed.append(litres * _read(density_at(density, time)))
    uncounted = False
    for time, litres in event_pairs(record.harvested, start, end, record.sample_order):
        try:
            check_step(time, litres, Channel.SAMPLED_VOLUME)
            listed.append(litres * _read(density_at(density, time)))
        except BalanceRefused:
            uncounted = True
    grams = math.fsum(listed)
    sampled = record.sampled_volume_l
    if sampled is None:
        return grams, uncounted
    clock = density.g_per_l.times_hours if isinstance(density, DensitySeries) else ()
    points = knots(start, end, sampled.times_hours, clock)
    middles = [(earlier + later) / 2 for earlier, later in pairwise(points)]
    for middle in middles:
        reader.online(sampled, middle, Channel.SAMPLED_VOLUME, None)
    reader.counted(sampled, start, end, Channel.SAMPLED_VOLUME)
    densities = {time: _read(density_at(density, time)) for time in (*points, *middles)}
    return grams + simpson(points, sampled, densities.__getitem__), uncounted


def _delivered_mass(
    delivered_g: Mapping[str, Series | Pairs],
    start: float,
    end: float,
    order: SampleOrder,
    reader: _Reader,
) -> dict[str, float]:
    delivered = {}
    for name, amount in delivered_g.items():
        if isinstance(amount, Series):
            delivered[name] = reader.counted(amount, start, end, Channel.DELIVERED, name)
        else:
            pairs = event_pairs(amount, start, end, order)
            if pairs:
                delivered[name] = math.fsum(grams for _, grams in pairs)
    return delivered


def mass_closure(
    record: ReactorRecord,
    start_hours: float,
    end_hours: float,
    *,
    delivered_g: Mapping[str, Series | Pairs],
    gas_exchange_g: Mapping[str, Series],
    absent: Collection[str],
    evaporation: Series | float | None = None,
    unmeasured_partial_harvests: tuple[float | None, ...] = (),
    density: Density | None = None,
    max_bracket_gap_hours: float,
) -> MassClosure | Refusal:
    """Return calculated over measured end broth mass, and their signed difference in grams.

    Solution deliveries are cumulative series or timed addition pairs in grams. Gas
    exchange holds signed cumulative grams, with zero for a gas declared absent.
    Evaporation is cumulative grams or a constant rate in g/h. Withdrawals from the
    well-mixed broth leave at the density at the time of the draw.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    _check(gas_exchange_g, absent)
    if record.final_harvest_hours is not None:
        end_hours = min(end_hours, record.final_harvest_hours)
        if end_hours <= start_hours:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS)
    try:
        volume = record.volume
        if volume is None:
            raise BalanceRefused(Refusal(RefusalReason.NO_VOLUME_CHANNEL, Channel.VOLUME))
        independent, density = independent_mass_basis(volume, density)
        reader = _Reader(max_bracket_gap_hours)
        start_mass, measured_end_mass = (
            _mass(independent, density, time, reader) for time in (start_hours, end_hours)
        )
        delivered = _delivered_mass(
            delivered_g, start_hours, end_hours, record.sample_order, reader
        )
        gas: dict[str, float | None] = dict.fromkeys(_GAS_CHANNELS)
        for name, channel in _GAS_CHANNELS.items():
            if name in absent:
                gas[name] = 0.0
            elif name in gas_exchange_g:
                series = gas_exchange_g[name]
                gas[name] = reader.change(series, start_hours, end_hours, channel, name)
        removed = (
            reader.counted(evaporation, start_hours, end_hours, Channel.REMOVED)
            if isinstance(evaporation, Series)
            else (evaporation or 0.0) * (end_hours - start_hours)
        )
        sampled, uncounted = _sampled(record, density, start_hours, end_hours, reader)
    except BalanceRefused as refused:
        return refused.refusal
    missing = record.missing_outflow_terms
    if evaporation is None:
        missing += ("evaporation",)
    if uncounted or any(
        time is None or event_in_window(time, start_hours, end_hours, record.sample_order)
        for time in unmeasured_partial_harvests
    ):
        missing += ("partial_harvest",)
    return MassClosure(
        start_hours=start_hours,
        end_hours=end_hours,
        start_mass_g=start_mass,
        delivered_g=delivered,
        net_oxygen_uptake_g=gas[OXYGEN],
        net_carbon_dioxide_release_g=gas[CARBON_DIOXIDE],
        sampled_g=sampled,
        removed_g=removed,
        measured_end_mass_g=measured_end_mass,
        withdrawal_source=record.withdrawal_source,
        volume_source=volume.source,
        missing_outflow_terms=missing,
    )


def _check(gas_exchange_g: Mapping[str, Series], absent: Collection[str]) -> None:
    if unknown := sorted(gas_exchange_g.keys() - _GAS_CHANNELS.keys()):
        raise ValueError(f"net gas exchange is oxygen or carbon dioxide, not {', '.join(unknown)}")
    if both := sorted(gas_exchange_g.keys() & set(absent)):
        raise ValueError(f"given and declared absent: {', '.join(both)}")


def independent_mass_basis(
    volume: WorkingVolume, density: Density | None
) -> tuple[MeasuredVolume | WeightOverDensity, Density]:
    """Return the volume and the density the masses and samples are read with, or refuse.

    A controller or reconstructed volume is calculated from the ledger the closure checks,
    so its end mass is not independent of it.
    """
    if isinstance(volume, WeightOverDensity):
        if density is not None:
            raise ValueError("a weight-over-density volume uses its own density")
        return volume, volume.density
    if not isinstance(volume, MeasuredVolume):
        raise BalanceRefused(Refusal(RefusalReason.END_MASS_NOT_INDEPENDENT, Channel.VOLUME))
    if volume.reading is VolumeReading.GASSED_LEVEL:
        raise BalanceRefused(Refusal(RefusalReason.GASSED_LEVEL, Channel.VOLUME))
    if density is None:
        raise BalanceRefused(Refusal(RefusalReason.BROTH_DENSITY_MISSING, Channel.VOLUME))
    return volume, density
