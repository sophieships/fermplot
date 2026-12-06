"""Fit the study effects model to one response of one study: a value or a named refusal.

Plain units in, no database. Ordinary least squares on the block, each factor as a
categorical term and every two-factor interaction, over independent units in a
canonical order (``docs/contracts/study-effects.md``).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import combinations, product
from typing import Literal

import numpy as np
from scipy import optimize, stats
from scipy.linalg import solve_triangular

from app.core.study_levels import ordered_study_levels
from app.services.study_outliers import OutlierTest, OutlierUnavailableReason, study_outlier_test

STUDY_MODEL_VERSION = 4
LEVERAGE_ONE = 1e-9
ROUNDING = 1e-12

Level = str | None


class Scale(StrEnum):
    """The scale a response is declared on before any fit; never chosen from one."""

    RAW = "raw"
    LOG = "log"


class RefusalReason(StrEnum):
    """Closed stable codes for every way the model declines to give a number."""

    UNDECLARED_REPLICATES = "undeclared_replicates"
    NON_FINITE_RESPONSE = "non_finite_response"
    NON_POSITIVE_RESPONSE = "non_positive_response"
    SINGLE_LEVEL_FACTOR = "single_level_factor"
    EMPTY_CELL = "empty_cell"
    NO_RESIDUAL_DEGREES_OF_FREEDOM = "no_residual_degrees_of_freedom"
    RANK_DEFICIENT = "rank_deficient"


class CellBudgetExceeded(Exception):
    """The fitted design needs more predicted cells than the caller can accept."""


class LeftOutReason(StrEnum):
    """Why a unit of the study is not in the fit."""

    MISSING_RESPONSE = "missing_response"


@dataclass(frozen=True, slots=True)
class StudyUnit:
    """One independent unit: its block, its level of each factor and its values.

    ``responses`` holds one value per run the unit combines, or a single value; ``None``
    marks a missing value. ``replicates_declared`` is false when the study does not say
    whether the unit is independent. Non-finite values are accepted here and
    refused by the fit.
    """

    unit_id: str
    block: str | None
    levels: Mapping[str, str]
    responses: Sequence[float | None]
    replicates_declared: bool

    def __post_init__(self) -> None:
        """Store a tuple and a copy; reject a value that is not a number or a non-text level."""
        responses = tuple(self.responses)
        for value in responses:
            if isinstance(value, bool) or not isinstance(value, int | float | None):
                raise ValueError(f"unit {self.unit_id}: a response must be a number or None")
        if not all(isinstance(level, str) for level in self.levels.values()):
            raise ValueError(f"unit {self.unit_id}: a factor level must be text")
        object.__setattr__(self, "responses", responses)
        object.__setattr__(self, "levels", dict(self.levels))


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why there is no number, with the unit or the term and levels that decided it.

    ``factors`` is empty when the block decided it, and ``levels`` then holds the block.
    """

    reason: RefusalReason
    unit_id: str | None = None
    factors: tuple[str, ...] = ()
    levels: tuple[Level, ...] = ()


@dataclass(frozen=True, slots=True)
class TermTest:
    """One term against the model without it and without the terms that contain it.

    ``factors`` is empty for the block. The denominator is the full model's residual.
    """

    factors: tuple[str, ...]
    sum_of_squares: float
    numerator_df: int
    denominator_df: int
    f_statistic: float
    p_value: float
    resolved: bool


@dataclass(frozen=True, slots=True)
class CellMean:
    """The model's mean of one combination of factor levels, averaged over the blocks."""

    levels: tuple[str, ...]
    units: int
    estimate: float
    low: float
    high: float

    @property
    def run(self) -> bool:
        """Whether this cell has a fitted unit."""
        return self.units > 0


@dataclass(frozen=True, slots=True)
class LevelMean:
    """The model's mean at one level of the block or a factor, over every other term.

    ``factor`` is ``None`` for the block.
    """

    factor: str | None
    level: Level
    estimate: float
    low: float
    high: float


@dataclass(frozen=True, slots=True)
class Effect:
    """One level's mean against the first level's: a difference, or a ratio on the log scale.

    ``factor`` is ``None`` for the block.
    """

    factor: str | None
    level: Level
    reference: Level
    estimate: float
    low: float
    high: float
    resolution_threshold: float
    detectable_effect: float
    resolved: bool


@dataclass(frozen=True, slots=True)
class UnitFit:
    """A unit in the fit, its response the mean of its values on the analysis scale.

    The standardised residual is ``None`` when the unit alone fixes a term's estimate or
    the residual standard deviation is zero.
    """

    unit_id: str
    response: float
    value_count: int
    standardised_residual: float | None


@dataclass(frozen=True, slots=True)
class LeftOutUnit:
    """A unit of the study that is not in the fit."""

    unit_id: str
    reason: LeftOutReason


@dataclass(frozen=True, slots=True)
class StudyEffects:
    """The fitted model; estimates and intervals are on the reported scale of ``scale``.

    The residual figures are on the analysis scale, natural logs for ``Scale.LOG``.
    """

    model_version: int
    scale: Scale
    comparison_family: Literal["each_effect_alone"]
    test_level: float
    power: float
    screening: bool
    factors: tuple[str, ...]
    residual_sd: float
    residual_df: int
    residual_sum_of_squares: float
    terms: tuple[TermTest, ...]
    cells: tuple[CellMean, ...]
    margins: tuple[LevelMean, ...]
    effects: tuple[Effect, ...]
    units: tuple[UnitFit, ...]
    left_out: tuple[LeftOutUnit, ...]
    outlier_test: OutlierTest | OutlierUnavailableReason


class _Design:
    """Treatment-coded columns of the block, the factors and their two-factor interactions."""

    def __init__(
        self, units: Sequence[StudyUnit], factors: tuple[str, ...], *, interactions: bool = True
    ) -> None:
        labels = {unit.block for unit in units if unit.block is not None}
        unblocked: tuple[Level, ...] = (None,) if any(u.block is None for u in units) else ()
        block_levels = unblocked + ordered_study_levels(labels)
        self.blocked = len(block_levels) > 1
        self.offset = int(self.blocked)
        self.factors = factors
        self.levels = [
            ordered_study_levels({unit.levels[name] for unit in units}) for name in factors
        ]
        self.variables: list[tuple[Level, ...]] = [block_levels] if self.blocked else []
        self.variables += self.levels
        indices = range(self.offset, len(self.variables))
        self.terms: list[tuple[int, ...]] = [(0,)] if self.blocked else []
        self.terms += [(index,) for index in indices]
        if interactions:
            self.terms += combinations(indices, 2)
        self.ends, end = [], 1
        for term in self.terms:
            end += math.prod(len(self.variables[v]) - 1 for v in term)
            self.ends.append(end)

    def values(self, unit: StudyUnit) -> tuple[Level, ...]:
        block = (unit.block,) if self.blocked else ()
        return block + tuple(unit.levels[name] for name in self.factors)

    def names(self, term: Sequence[int]) -> tuple[str, ...]:
        return tuple(self.factors[v - self.offset] for v in term if v >= self.offset)

    def factor(self, variable: int) -> str | None:
        return None if variable < self.offset else self.factors[variable - self.offset]

    def row(self, fixed: Mapping[int, Level]) -> np.ndarray:
        """Design row with ``fixed`` variables at a level and the rest averaged equally."""

        def weight(variable: int, level: int) -> float:
            levels = self.variables[variable]
            if variable not in fixed:
                return 1 / len(levels)
            return 1.0 if levels.index(fixed[variable]) == level else 0.0

        values = [1.0]
        for term in self.terms:
            for combo in product(*(range(1, len(self.variables[v])) for v in term)):
                weights = (weight(v, level) for v, level in zip(term, combo, strict=True))
                values.append(math.prod(weights))
        return np.array(values)

    def columns(self, index: int) -> list[int]:
        return list(range(self.ends[index - 1] if index else 1, self.ends[index]))


def _check_call(units: Sequence[StudyUnit], factors: tuple[str, ...]) -> None:
    if not factors or len(set(factors)) != len(factors):
        raise ValueError("factors must be at least one name, each named once")
    if len({unit.unit_id for unit in units}) != len(units):
        raise ValueError("unit ids must be distinct")
    for unit in units:
        if set(unit.levels) != set(factors):
            raise ValueError(f"unit {unit.unit_id} must have one level for each factor")


def _responses(
    units: Sequence[StudyUnit], scale: Scale
) -> tuple[list[tuple[StudyUnit, float, int]], list[LeftOutUnit]] | Refusal:
    for unit in units:
        if not unit.replicates_declared:
            return Refusal(RefusalReason.UNDECLARED_REPLICATES, unit_id=unit.unit_id)
    used, left_out = [], []
    for unit in units:
        values = [value for value in unit.responses if value is not None]
        if not all(map(math.isfinite, values)):
            return Refusal(RefusalReason.NON_FINITE_RESPONSE, unit_id=unit.unit_id)
        if scale is Scale.LOG and any(value <= 0 for value in values):
            return Refusal(RefusalReason.NON_POSITIVE_RESPONSE, unit_id=unit.unit_id)
        if not values:
            left_out.append(LeftOutUnit(unit.unit_id, LeftOutReason.MISSING_RESPONSE))
            continue
        analysed = list(map(math.log, values)) if scale is Scale.LOG else values
        used.append((unit, math.fsum(analysed) / len(analysed), len(values)))
    return used, left_out


def _design_refusal(design: _Design, cells: list[tuple[Level, ...]]) -> Refusal | None:
    for index in range(design.offset, len(design.variables)):
        if len(design.variables[index]) < 2:
            return Refusal(RefusalReason.SINGLE_LEVEL_FACTOR, factors=design.names([index]))
    for term in design.terms:
        seen = {tuple(cell[v] for v in term) for cell in cells}
        for combo in product(*(design.variables[v] for v in term)):
            if combo not in seen:
                return Refusal(RefusalReason.EMPTY_CELL, factors=design.names(term), levels=combo)
    return None


def _model_matrix(design: _Design, cells: list[tuple[Level, ...]]) -> np.ndarray | Refusal:
    refusal = _design_refusal(design, cells)
    if refusal is not None:
        return refusal
    if len(cells) <= design.ends[-1]:
        return Refusal(RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM)
    x = np.array([design.row(dict(enumerate(cell))) for cell in cells])
    for term, end in zip(design.terms, design.ends, strict=True):
        if np.linalg.matrix_rank(x[:, :end]) < end:
            return Refusal(RefusalReason.RANK_DEFICIENT, factors=design.names(term))
    return x


def _projection(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    q, _ = np.linalg.qr(x)
    return q @ (q.T @ y)


def _deleted_residual_sum_of_squares(x: np.ndarray, y: np.ndarray, index: int) -> float:
    kept = np.arange(len(y)) != index
    responses = y[kept]
    residuals = responses - _projection(x[kept], responses)
    return float(residuals @ residuals)


def _detectable_multiplier(df: int, critical: float, level: float, power: float) -> float:
    if power == level:
        return 0.0

    def shortfall(delta: float) -> float:
        return float(stats.nct.sf(critical, df, delta) + stats.nct.sf(critical, df, -delta)) - power

    upper = 1.0
    while shortfall(upper) < 0:
        upper *= 2
    return optimize.brentq(shortfall, 0.0, upper, xtol=1e-13)


class _Fit:
    def __init__(self, x: np.ndarray, y: np.ndarray, scale: Scale, test_level: float) -> None:
        q, r = np.linalg.qr(x)
        self.beta = solve_triangular(r, q.T @ y)
        self.r_inv = solve_triangular(r, np.eye(r.shape[0]))
        # Least squares leaves rounding error where the model reproduces the data, and
        # the ratio of two such errors would read as a test statistic.
        self.floor = ROUNDING * float(np.linalg.norm(y)) / math.sqrt(len(y))
        residuals = y - q @ (q.T @ y)
        rss = self.sum_of_squares(residuals)
        self.residuals = residuals if rss > 0 else np.zeros_like(residuals)
        self.leverage = np.sum(q * q, axis=1)
        self.df = x.shape[0] - x.shape[1]
        self.rss = rss
        self.sd = math.sqrt(self.rss / self.df)
        self.test_level = test_level
        self.critical = float(stats.t.isf(test_level / 2, self.df))
        self.back = math.exp if scale is Scale.LOG else float

    def sum_of_squares(self, values: np.ndarray) -> float:
        total = float(values @ values)
        return total if total > len(values) * self.floor**2 else 0.0

    def estimate(self, row: np.ndarray) -> tuple[float, float]:
        value = float(row @ self.beta)
        error = self.sd * float(np.linalg.norm(self.r_inv.T @ row))
        return (value if abs(value) > self.floor else 0.0), error

    def interval(self, row: np.ndarray) -> tuple[float, float, float]:
        value, error = self.estimate(row)
        width = self.critical * error
        return self.back(value), self.back(value - width), self.back(value + width)

    def standardised(self, index: int) -> float | None:
        # A unit alone in a cell a term needs has leverage one and a zero residual by
        # construction; dividing rounding error by rounding error would flag it.
        spare = 1.0 - float(self.leverage[index])
        if self.sd == 0 or spare <= LEVERAGE_ONE:
            return None
        return float(self.residuals[index]) / (self.sd * math.sqrt(spare))


def _term_tests(design: _Design, x: np.ndarray, y: np.ndarray, fit: _Fit) -> list[TermTest]:
    tests = []
    mean_error = fit.rss / fit.df
    for index, term in enumerate(design.terms):
        reduced = [0] + [
            column
            for other_index, other in enumerate(design.terms)
            if not set(term) <= set(other)
            for column in design.columns(other_index)
        ]
        augmented = sorted(reduced + design.columns(index))
        change = _projection(x[:, augmented], y) - _projection(x[:, reduced], y)
        sum_of_squares = fit.sum_of_squares(change)
        df = len(design.columns(index))
        if mean_error > 0:
            f_statistic = sum_of_squares / df / mean_error
        else:
            f_statistic = math.inf if sum_of_squares > 0 else 0.0
        p_value = float(stats.f.sf(f_statistic, df, fit.df))
        tests.append(
            TermTest(
                factors=design.names(term),
                sum_of_squares=sum_of_squares,
                numerator_df=df,
                denominator_df=fit.df,
                f_statistic=f_statistic,
                p_value=p_value,
                resolved=p_value < fit.test_level,
            )
        )
    return tests


def _margins(design: _Design, fit: _Fit, power: float) -> tuple[list[LevelMean], list[Effect]]:
    margins, effects = [], []
    multiplier = _detectable_multiplier(fit.df, fit.critical, fit.test_level, power)
    for variable, levels in enumerate(design.variables):
        factor = design.factor(variable)
        rows = [design.row({variable: level}) for level in levels]
        for level, row in zip(levels, rows, strict=True):
            margins.append(LevelMean(factor, level, *fit.interval(row)))
        for level, row in zip(levels[1:], rows[1:], strict=True):
            contrast = row - rows[0]
            value, error = fit.estimate(contrast)
            threshold = fit.critical * error
            effects.append(
                Effect(
                    factor,
                    level,
                    levels[0],
                    *fit.interval(contrast),
                    resolution_threshold=fit.back(threshold),
                    detectable_effect=fit.back(multiplier * error),
                    resolved=abs(value) > threshold,
                )
            )
    return margins, effects


def fit_study_effects(
    units: Sequence[StudyUnit],
    factors: Sequence[str],
    scale: Scale,
    *,
    test_level: float,
    power: float,
    max_cells: int | None = None,
) -> StudyEffects | Refusal:
    """Return the study effects model of one response, or why it gives no number.

    Select the model from every unit given, including units whose response is missing.
    Fit the selected model to the units with values.

    Raises:
        ValueError: no factor, a factor named twice, a repeated unit id, a unit without
            exactly one level per factor, an invalid scale, or an invalid test level or power.
        CellBudgetExceeded: the fitted design has more cells than ``max_cells`` allows.
    """
    names = tuple(factors)
    scale = Scale(scale)
    if not 0 < test_level <= power < 1:
        raise ValueError("Require 0 < test level <= power < 1")
    ordered = sorted(units, key=lambda unit: unit.unit_id)
    _check_call(ordered, names)
    design = _Design(ordered, names)
    x = _model_matrix(design, [design.values(unit) for unit in ordered])
    screening = isinstance(x, Refusal)
    if screening:
        design = _Design(ordered, names, interactions=False)
    responses = _responses(ordered, scale)
    if isinstance(responses, Refusal):
        return responses
    used, left_out = responses
    cells = [design.values(unit) for unit, _, _ in used]
    if screening or left_out:
        x = _model_matrix(design, cells)
    if isinstance(x, Refusal):
        return x
    if max_cells is not None and math.prod(map(len, design.levels)) > max_cells:
        raise CellBudgetExceeded
    y = np.array([response for _, response, _ in used])
    fit = _Fit(x, y, scale, test_level)
    fits = [
        UnitFit(unit.unit_id, response, count, fit.standardised(index))
        for index, (unit, response, count) in enumerate(used)
    ]
    factor_cells = Counter(cell[design.offset :] for cell in cells)
    cell_means = [
        CellMean(
            combo,
            factor_cells[combo],
            *fit.interval(design.row(dict(enumerate(combo, design.offset)))),
        )
        for combo in product(*design.levels)
    ]
    margins, effects = _margins(design, fit, power)
    return StudyEffects(
        model_version=STUDY_MODEL_VERSION,
        scale=scale,
        comparison_family="each_effect_alone",
        test_level=test_level,
        power=power,
        screening=screening,
        factors=names,
        residual_sd=fit.sd,
        residual_df=fit.df,
        residual_sum_of_squares=fit.rss,
        terms=tuple(_term_tests(design, x, y, fit)),
        cells=tuple(cell_means),
        margins=tuple(margins),
        effects=tuple(effects),
        units=tuple(fits),
        left_out=tuple(left_out),
        outlier_test=study_outlier_test(
            ((unit.unit_id, unit.standardised_residual) for unit in fits),
            residual_df=fit.df,
            residual_sum_of_squares=fit.rss,
            significance_level=test_level,
            deleted_rss_floor=(len(y) - 1) * fit.floor**2,
            refit_rss_without=lambda index: _deleted_residual_sum_of_squares(x, y, index),
        ),
    )
