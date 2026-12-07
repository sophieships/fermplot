"""Reduce admitted balance assay readings to one value per sample time."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby
from statistics import mean
from typing import Literal
from uuid import UUID

from app.core.analysis_balance_choices import REPEAT_ADVISORY_THRESHOLD
from app.core.exact_ratio import parse_ratio
from app.services.scientific_methods import Observation, ReasonCode, RunEvaluationInput

AdmittedReading = tuple[float, float, Observation]
RepeatLevel = Literal["injections", "aliquots", "samples"]


@dataclass(frozen=True, slots=True, kw_only=True)
class BalanceObservation(Observation):
    """One assay reading with its sample and preparation labels and its reading origin ID."""

    sample_id: UUID
    sample_code: str
    aliquot: str | None = None
    injection: str | None = None


@dataclass(frozen=True, slots=True)
class BalanceEvaluationInput(RunEvaluationInput):
    """A resolved input with repeat thresholds and any resolver refusal."""

    repeat_limit: float | None = None
    repeat_advisory_threshold: float = REPEAT_ADVISORY_THRESHOLD
    resolver_reason: ReasonCode | None = None
    resolver_time_hours: float | None = None


@dataclass(frozen=True, slots=True)
class RepeatGroup:
    """A pooled concentration and every reading that contributed at its time."""

    time_hours: float
    value: float
    readings: tuple[BalanceObservation, ...]


@dataclass(frozen=True, slots=True)
class RepeatDisagreement:
    """Readings above their threshold, with undefined spread at a zero mean."""

    time_hours: float
    level: RepeatLevel
    readings: tuple[BalanceObservation, ...]
    relative_spread: Fraction | None
    threshold: Fraction
    withheld: bool

    @property
    def exceeds_threshold(self) -> bool:
        """Return whether the spread is undefined or exceeds the threshold."""
        return self.relative_spread is None or self.relative_spread > self.threshold


@dataclass(frozen=True, slots=True)
class RepeatReduction:
    """The reduced assay points, opening assay origins and repeat evidence for one input."""

    points: list[tuple[float, float]]
    origins: dict[float, str]
    groups: tuple[RepeatGroup, ...]
    disagreements: tuple[RepeatDisagreement, ...]


@dataclass(frozen=True, slots=True)
class _Pool:
    value: Fraction
    readings: tuple[BalanceObservation, ...]


def reduce_assay_repeats(
    admitted: Sequence[AdmittedReading],
    *,
    limit: float | None = None,
    advisory_threshold: float = REPEAT_ADVISORY_THRESHOLD,
) -> RepeatReduction:
    """Average quantitative sample readings in their hierarchy and retain spread evidence."""
    threshold = parse_ratio(advisory_threshold if limit is None else limit)
    if threshold < 0:
        raise ValueError("repeat spread threshold must be non-negative")
    points: list[tuple[float, float]] = []
    origins: dict[float, str] = {}
    groups: list[RepeatGroup] = []
    disagreements: list[RepeatDisagreement] = []

    def pool(parts: Sequence[_Pool], level: RepeatLevel, time: float) -> _Pool:
        values = [part.value for part in parts]
        pooled = mean(values)
        readings = tuple(reading for part in parts for reading in part.readings)
        width = max(values) - min(values)
        if width:
            spread = width / abs(pooled) if pooled else None
            disagreement = RepeatDisagreement(
                time, level, readings, spread, threshold, limit is not None
            )
            if disagreement.exceeds_threshold:
                disagreements.append(disagreement)
        return _Pool(pooled, readings)

    def sample_mean(readings: Sequence[_Pool], time: float) -> _Pool:
        aliquots = [
            pool(list(injections), "injections", time)
            for _, injections in groupby(readings, key=lambda part: part.readings[0].aliquot)
        ]
        return pool(aliquots, "aliquots", time)

    for time, at_time in groupby(sorted(admitted, key=lambda row: row[0]), key=lambda row: row[0]):
        rows = list(at_time)
        origin = min((obs.origin_id for _, _, obs in rows if obs.censoring is None), default=None)
        if origin is not None:
            origins[time] = origin
        quantitative = [
            (value, obs)
            for _, value, obs in rows
            if isinstance(obs, BalanceObservation) and obs.censoring is None
        ]
        if len(rows) == 1 or len(quantitative) != len(rows):
            points.extend((time, value) for _, value, _ in rows)
            continue
        quantitative.sort(
            key=lambda row: (
                row[1].sample_id,
                row[1].aliquot is not None,
                row[1].aliquot or "",
                row[1].injection or "",
                row[1].origin_id,
            )
        )
        readings = [_Pool(parse_ratio(value), (obs,)) for value, obs in quantitative]
        samples = [
            sample_mean(list(readings_in_sample), time)
            for _, readings_in_sample in groupby(
                readings, key=lambda part: part.readings[0].sample_id
            )
        ]
        combined = pool(samples, "samples", time)
        value = float(combined.value)
        points.append((time, value))
        groups.append(RepeatGroup(time, value, combined.readings))
    return RepeatReduction(points, origins, tuple(groups), tuple(disagreements))
