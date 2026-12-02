"""Turning a run's stored data into the inputs of a reactor balance (``reactor_record``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.models.domain import Sample
from app.services.reactor_record import Pairs, WithdrawalSource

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
