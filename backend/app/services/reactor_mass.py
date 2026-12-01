"""Close a vessel's broth mass: the mass calculated from its streams against the scale.

Series in canonical units (g, L, h) in, a value or a closed refusal out; no database
(``docs/contracts/reactor-closure.md``, "Mass").
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise

from app.services.reactor_balance import (
    Channel,
    Refusal,
    RefusalReason,
    density_at,
    online_value,
)
from app.services.reactor_elements import CARBON_DIOXIDE, OXYGEN, Coverage
from app.services.reactor_reading import between, check_call, knots, segments, simpson
from app.services.reactor_record import (
    Density,
    DensitySeries,
    MeasuredVolume,
    ReactorRecord,
    Series,
    VolumeReading,
    VolumeSource,
    WeightOverDensity,
    WithdrawalSource,
    WorkingVolume,
)

_GAS_CHANNELS = {OXYGEN: Channel.DELIVERED, CARBON_DIOXIDE: Channel.REMOVED}


class ScaleReading(StrEnum):
    """What the scale under a weight-over-density volume reads."""

    BROTH = "broth"
    VESSEL_AND_BROTH = "vessel_and_broth"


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
    calculated_end_mass_g: float
    measured_end_mass_g: float
    closure: float
    unaccounted_g: float
    coverage: Coverage
    missing_terms: tuple[str, ...]
    withdrawal_source: WithdrawalSource
    volume_source: VolumeSource


class _Refused(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.reason)
        self.refusal = refusal


def _read(value: float | Refusal) -> float:
    if isinstance(value, Refusal):
        raise _Refused(value)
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
        for right in segments(series, start, end):
            if series.values[right] < series.values[right - 1]:
                time = series.times_hours[right - 1]
                raise _Refused(Refusal(RefusalReason.DECREASING_COUNTER, channel, name, time))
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
        raise _Refused(Refusal(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, None, time))
    return mass


def _sampled(
    record: ReactorRecord, density: Density, start: float, end: float, reader: _Reader
) -> float:
    if record.withdrawals is not None:
        grams = []
        for time, litres in between(record.withdrawals, start, end):
            if litres < 0:
                channel = Channel.SAMPLED_VOLUME
                raise _Refused(Refusal(RefusalReason.DECREASING_COUNTER, channel, None, time))
            grams.append(litres * _read(density_at(density, time)))
        return math.fsum(grams)
    sampled = record.sampled_volume_l
    if sampled is None:
        return 0.0
    clock = density.g_per_l.times_hours if isinstance(density, DensitySeries) else ()
    points = knots(start, end, sampled.times_hours, clock)
    middles = [(earlier + later) / 2 for earlier, later in pairwise(points)]
    for middle in middles:
        reader.online(sampled, middle, Channel.SAMPLED_VOLUME, None)
    reader.counted(sampled, start, end, Channel.SAMPLED_VOLUME)
    densities = {time: _read(density_at(density, time)) for time in (*points, *middles)}
    return simpson(points, sampled, densities.__getitem__)


def mass_closure(
    record: ReactorRecord,
    start_hours: float,
    end_hours: float,
    *,
    delivered_g: Mapping[str, Series],
    gas_exchange_g: Mapping[str, Series],
    absent: Collection[str],
    removed_g: Series | None = None,
    density: Density | None = None,
    scale_reads: ScaleReading | None = None,
    max_bracket_gap_hours: float,
) -> MassClosure | Refusal:
    """Return calculated over measured end broth mass, and their signed difference in grams.

    The calculated end mass is the start mass plus each solution's cumulative mass
    delivered, plus net oxygen uptake, less net carbon dioxide release, the sampled mass and
    ``removed_g``. ``gas_exchange_g`` holds the signed cumulative net exchange of ``oxygen``
    and ``carbon_dioxide`` in grams, as ``reactor_gas`` gives it. A gas declared in
    ``absent`` counts 0; one neither given nor absent is missing and makes the result
    partial. The start and end masses come from a weight-over-density scale that reads the
    broth, or from an ungassed measured volume times ``density``; sampled volume is
    weighed at the same density. Any other volume is refused with
    ``end_mass_not_independent``.

    Raises:
        ValueError: a bound or the gap is not a number or the bounds are reversed; a gas
            other than oxygen or carbon dioxide is given, or one is given and declared
            absent; a measured volume has no ``density`` or a weight-over-density volume
            has one; or ``scale_reads`` is missing for a weight-over-density volume or
            given for any other.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    _check(gas_exchange_g, absent)
    try:
        volume = record.volume
        if volume is None:
            raise _Refused(Refusal(RefusalReason.NO_VOLUME_CHANNEL))
        independent, density = _independent(volume, density, scale_reads)
        reader = _Reader(max_bracket_gap_hours)
        start_mass, measured_end_mass = (
            _mass(independent, density, time, reader) for time in (start_hours, end_hours)
        )
        delivered = {
            name: reader.counted(series, start_hours, end_hours, Channel.DELIVERED, name)
            for name, series in delivered_g.items()
        }
        gas: dict[str, float | None] = dict.fromkeys(_GAS_CHANNELS)
        for name, channel in _GAS_CHANNELS.items():
            if name in absent:
                gas[name] = 0.0
            elif name in gas_exchange_g:
                series = gas_exchange_g[name]
                gas[name] = reader.change(series, start_hours, end_hours, channel, name)
        removed = (
            0.0
            if removed_g is None
            else reader.change(removed_g, start_hours, end_hours, Channel.REMOVED)
        )
        sampled = _sampled(record, density, start_hours, end_hours, reader)
    except _Refused as refused:
        return refused.refusal
    uptake, release = gas[OXYGEN], gas[CARBON_DIOXIDE]
    calculated = math.fsum(
        [start_mass, *delivered.values(), uptake or 0.0, -(release or 0.0), -sampled, -removed]
    )
    missing = tuple(name for name, grams in gas.items() if grams is None)
    return MassClosure(
        start_hours=start_hours,
        end_hours=end_hours,
        start_mass_g=start_mass,
        delivered_g=delivered,
        net_oxygen_uptake_g=uptake,
        net_carbon_dioxide_release_g=release,
        sampled_g=sampled,
        removed_g=removed,
        calculated_end_mass_g=calculated,
        measured_end_mass_g=measured_end_mass,
        closure=calculated / measured_end_mass,
        unaccounted_g=calculated - measured_end_mass,
        coverage=Coverage.PARTIAL if missing else Coverage.COMPLETE,
        missing_terms=missing,
        withdrawal_source=record.withdrawal_source,
        volume_source=volume.source,
    )


def _check(gas_exchange_g: Mapping[str, Series], absent: Collection[str]) -> None:
    if unknown := sorted(gas_exchange_g.keys() - _GAS_CHANNELS.keys()):
        raise ValueError(f"net gas exchange is oxygen or carbon dioxide, not {', '.join(unknown)}")
    if both := sorted(gas_exchange_g.keys() & set(absent)):
        raise ValueError(f"given and declared absent: {', '.join(both)}")


def _independent(
    volume: WorkingVolume, density: Density | None, scale_reads: ScaleReading | None
) -> tuple[MeasuredVolume | WeightOverDensity, Density]:
    """Return the volume and the density the masses and samples are read with, or refuse.

    A controller or reconstructed volume is calculated from the ledger the closure checks,
    and a scale that reads the vessel too has no tare to take off, so neither end mass is
    independent broth mass.
    """
    if isinstance(volume, WeightOverDensity):
        if scale_reads is None or density is not None:
            raise ValueError("a weight-over-density volume states its scale and uses its density")
        if ScaleReading(scale_reads) is ScaleReading.VESSEL_AND_BROTH:
            raise _Refused(Refusal(RefusalReason.END_MASS_NOT_INDEPENDENT, Channel.VOLUME))
        return volume, volume.density
    if not isinstance(volume, MeasuredVolume):
        raise _Refused(Refusal(RefusalReason.END_MASS_NOT_INDEPENDENT, Channel.VOLUME))
    if scale_reads is not None or density is None:
        raise ValueError("a measured volume is weighed with a density and has no scale")
    if volume.reading is VolumeReading.GASSED_LEVEL:
        raise _Refused(Refusal(RefusalReason.GASSED_LEVEL, Channel.VOLUME))
    return volume, density
