"""Turning a run's stored data into the inputs of a reactor balance (``reactor_record``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.models.domain import Sample
from app.schemas.run_volumes import (
    DensityFromConstant,
    DensityFromSeries,
    DensityFromValue,
    RunVolumeSourceDeclare,
)
from app.services.reactor_record import (
    ControllerVolume,
    Density,
    DensityConstant,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    Pairs,
    ReconstructedVolume,
    Series,
    VolumeReading,
    WeightOverDensity,
    WithdrawalSource,
    WorkingVolume,
)

_ML_PER_L = 1000.0


@dataclass(frozen=True, slots=True)
class Withdrawals:
    """How a run's sampling reaches the balance, and which samples kept it from the list.

    ``withdrawals`` is the ``ReactorRecord.withdrawals`` list, one (hours, litres) pair per
    sample in time order, and is set only when ``source`` is ``samples``. The sample codes
    in ``without_time`` and ``without_volume`` are those that cannot be placed in it.
    """

    source: WithdrawalSource
    withdrawals: Pairs | None
    without_time: tuple[str, ...] = ()
    without_volume: tuple[str, ...] = ()

    @property
    def samples_without_volume(self) -> int:
        """The number of samples that record no volume."""
        return len(self.without_volume)


def sample_withdrawals(samples: Sequence[Sample], *, has_sampled_volume: bool) -> Withdrawals:
    """Return the balance's withdrawal input from a run's samples.

    A run with a ``sampled_volume`` channel counts sampling from the channel, and its
    samples are not read. Otherwise every sample must have a time and a volume: one that
    lacks either makes the source ``not_supplied``, because a list without it would count
    too little withdrawn. A run with no samples withdrew nothing.
    """
    if has_sampled_volume:
        return Withdrawals(WithdrawalSource.CHANNEL, None)
    pairs: list[tuple[float, float]] = []
    without_time: list[str] = []
    without_volume: list[str] = []
    for sample in sorted(samples, key=lambda sample: sample.sample_code):
        time, volume = sample.sample_time_hours, sample.volume_ml
        if time is None:
            without_time.append(sample.sample_code)
        if volume is None:
            without_volume.append(sample.sample_code)
        if time is not None and volume is not None:
            pairs.append((time, volume / _ML_PER_L))
    if without_time or without_volume:
        return Withdrawals(
            WithdrawalSource.NOT_SUPPLIED, None, tuple(without_time), tuple(without_volume)
        )
    return Withdrawals(WithdrawalSource.SAMPLES, tuple(sorted(pairs, key=lambda pair: pair[0])))


def _density(
    declaration: RunVolumeSourceDeclare, channels: Mapping[UUID, Series]
) -> Density | None:
    match declaration.density:
        case DensityFromSeries(metric_id=metric_id):
            series = channels.get(metric_id)
            return None if series is None else DensitySeries(series)
        case DensityFromValue(g_per_l=g_per_l, start_hours=start, end_hours=end):
            return DensityValue(g_per_l, start, end)
        case DensityFromConstant(g_per_l=g_per_l, source=source):
            return DensityConstant(g_per_l, source)
    return None


def working_volume(
    declaration: RunVolumeSourceDeclare | None, channels: Mapping[UUID, Series]
) -> WorkingVolume | None:
    """Return the run's working volume in the form of its declared source.

    ``declaration`` is the stored one (``run_volume_sources.volume_declaration``), and
    ``channels`` holds the run's series by metric id: a volume in litres, a broth mass in
    grams and a density in g/L. A run that declares no source, or that lacks the channel
    its declaration or its density series names, has no volume. A gassed level, a density
    that does not cover a time and a density at or below zero reach the balance, which
    refuses them.
    """
    if declaration is None:
        return None
    series = channels.get(declaration.metric_id)
    if series is None:
        return None
    match declaration.source:
        case "measured":
            return MeasuredVolume(series, VolumeReading(declaration.reading))
        case "controller":
            return ControllerVolume(series)
        case "reconstructed":
            return ReconstructedVolume(series)
    density = _density(declaration, channels)
    return None if density is None else WeightOverDensity(series, density)
