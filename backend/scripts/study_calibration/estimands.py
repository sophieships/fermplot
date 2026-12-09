"""What each reported effect estimates, from the expected response of every unit type.

Each truth is linear in the expected responses on the analysis scale (on the log scale the
expected logarithm, so a log-scale truth is a difference of expected logs), so its Monte
Carlo error follows from the spread of the truth replicates of each type:

- ``expected_estimate``: the model fitted to the expected unit responses. The fit is
  linear in the responses, so this is the expectation of the reported estimate in this
  design whatever the true means are.
- ``equal_weight_design``: each level against the reference, averaged with equal weight
  over every block and level of the other factors, of the mean expected response of the
  units at each grid point; absent when a grid point has no unit.
- ``equal_weight_normal``: the same over what a normal unit at each grid point is
  expected to give, matching every variable but the unused factor, which never reaches a
  recipe: the effect the generator plants, without the anomalous unit.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from statistics import fmean, variance

from app.services.study_effects import Scale, StudyEffects, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan
from app.services.study_effects_matrix import Refusal
from scripts.study_calibration.design import (
    CONTROL_LEVELS,
    NUMERIC_FACTORS,
    UNUSED_FACTOR,
    DesignUnit,
    study_units,
)

EffectKey = tuple[str | None, str, str]
Point = Mapping[str | None, str | None]
TRUTHS = ("expected_estimate", "equal_weight_design", "equal_weight_normal")


@dataclass(frozen=True, slots=True)
class KindStats:
    """The truth replicates of one unit type on one response, on the analysis scale."""

    runs: int
    mean: float
    variance: float

    @classmethod
    def of(cls, values: Sequence[float]) -> KindStats | None:
        """Summarise at least two replicates; fewer give no variance and no stats."""
        if len(values) < 2:
            return None
        return cls(len(values), fmean(values), variance(values))


@dataclass(frozen=True, slots=True)
class Truth:
    """A truth's value and the standard error it inherits from the truth replicates."""

    value: float
    mc_se: float


@dataclass(frozen=True, slots=True)
class EffectSpec:
    """One effect the model reports: the block (``None``) or a factor, a level, its reference."""

    factor: str | None
    level: str
    reference: str


def _fit(units: Sequence[DesignUnit], factors: tuple[str, ...], expected: Mapping[str, float]):
    values = {unit.label: expected[unit.kind] for unit in units}
    fit = fit_study_effects(
        study_units(units, factors, values),
        factors,
        Scale.RAW,
        test_level=0.05,
        power=0.80,
        declared_numeric=NUMERIC_FACTORS,
        comparisons=ComparisonPlan(controls=CONTROL_LEVELS),
    )
    if isinstance(fit, Refusal):
        raise ValueError(f"the design refuses: {fit.reason} {fit.factors} {fit.levels}")
    if not isinstance(fit, StudyEffects):
        raise ValueError("Calibrating fitted margins requires residual degrees of freedom.")
    return fit


def reported_effects(units: Sequence[DesignUnit], factors: tuple[str, ...]) -> list[EffectSpec]:
    """Every effect the model reports for this design, in its order."""
    fit = _fit(units, factors, dict.fromkeys((unit.kind for unit in units), 0.0))
    return [
        EffectSpec(effect.factor, str(effect.level), str(effect.reference))
        for effect in fit.effects
    ]


def expected_estimate(
    units: Sequence[DesignUnit], factors: tuple[str, ...], expected: Mapping[str, float]
) -> dict[EffectKey, float | None]:
    """The model's effects fitted to the expected response of each unit."""
    fit = _fit(units, factors, expected)
    return {
        (effect.factor, str(effect.level), str(effect.reference)): effect.estimate
        for effect in fit.effects
    }


def _variables(
    units: Sequence[DesignUnit], factors: tuple[str, ...]
) -> dict[str | None, Sequence[str | None]]:
    blocks = sorted({unit.block for unit in units}, key=str)
    variables: dict[str | None, Sequence[str | None]] = {None: blocks} if len(blocks) > 1 else {}
    for name in factors:
        variables[name] = sorted({unit.levels[name] for unit in units})
    return variables


def _place(unit: DesignUnit, variable: str | None) -> str | None:
    return unit.block if variable is None else unit.levels[variable]


def equal_weight(
    units: Sequence[DesignUnit],
    factors: tuple[str, ...],
    effects: Sequence[EffectSpec],
    mean_at: Callable[[Point], float | None],
) -> dict[EffectKey, float | None]:
    """Each effect averaged with equal weight over the grid of every other variable."""
    variables = _variables(units, factors)
    truths: dict[EffectKey, float | None] = {}
    for effect in effects:
        others = [name for name in variables if name != effect.factor]
        differences = []
        for levels in product(*(variables[name] for name in others)):
            point = dict(zip(others, levels, strict=True))
            high = mean_at({**point, effect.factor: effect.level})
            low = mean_at({**point, effect.factor: effect.reference})
            if high is None or low is None:
                differences = None
                break
            differences.append(high - low)
        truths[(effect.factor, effect.level, effect.reference)] = (
            None if differences is None else math.fsum(differences) / len(differences)
        )
    return truths


def design_mean(
    units: Sequence[DesignUnit], expected: Mapping[str, float]
) -> Callable[[Point], float | None]:
    """The mean expected response of the units at a grid point, or ``None`` with none."""

    def mean_at(point: Point) -> float | None:
        found = [
            expected[unit.kind]
            for unit in units
            if all(_place(unit, name) == level for name, level in point.items())
        ]
        return fmean(found) if found else None

    return mean_at


def normal_mean(
    units: Sequence[DesignUnit], expected: Mapping[str, float]
) -> Callable[[Point], float | None]:
    """The expected response of a normal unit at a grid point's block and recipe levels."""

    def mean_at(point: Point) -> float | None:
        recipe = {name: level for name, level in point.items() if name != UNUSED_FACTOR}
        found = {
            unit.kind
            for unit in units
            if unit.normal and all(_place(unit, name) == level for name, level in recipe.items())
        }
        return fmean(expected[kind] for kind in sorted(found)) if found else None

    return mean_at


def functionals(
    units: Sequence[DesignUnit], factors: tuple[str, ...]
) -> dict[str, Callable[[Mapping[str, float]], dict[EffectKey, float | None]]]:
    """Each truth as a function of the expected response of every unit type."""
    effects = reported_effects(units, factors)
    return {
        "expected_estimate": lambda expected: expected_estimate(units, factors, expected),
        "equal_weight_design": lambda expected: equal_weight(
            units, factors, effects, design_mean(units, expected)
        ),
        "equal_weight_normal": lambda expected: equal_weight(
            units, factors, effects, normal_mean(units, expected)
        ),
    }


def linear_truths(
    functional: Callable[[Mapping[str, float]], dict[EffectKey, float | None]],
    kinds: Sequence[str],
    stats: Mapping[str, KindStats | None],
) -> dict[EffectKey, Truth | None]:
    """Evaluate a linear truth at the replicate means, with its Monte Carlo error.

    The weight of each type is the functional at that type's indicator; a truth that
    needs a type without stats, or is undefined, is ``None``.
    """
    weights: dict[EffectKey, dict[str, float] | None] = {}
    for kind in kinds:
        for key, value in functional({other: float(other == kind) for other in kinds}).items():
            if value is None:
                weights[key] = None
            elif (row := weights.setdefault(key, {})) is not None:
                row[kind] = value
    truths: dict[EffectKey, Truth | None] = {}
    for key, row in weights.items():
        used = {kind: weight for kind, weight in (row or {}).items() if weight != 0.0}
        terms = [
            (weight, entry)
            for kind, weight in used.items()
            if (entry := stats.get(kind)) is not None
        ]
        if row is None or len(terms) != len(used):
            truths[key] = None
            continue
        value = math.fsum(weight * entry.mean for weight, entry in terms)
        error = math.fsum(weight**2 * entry.variance / entry.runs for weight, entry in terms)
        truths[key] = Truth(value, math.sqrt(error))
    return truths
