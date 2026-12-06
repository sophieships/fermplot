"""Select study effects terms on declared units and fit responses by ordinary least squares."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from itertools import combinations, product
from typing import Literal

import numpy as np

from app.core.study_levels import ordered_study_levels
from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import EffectsOmittedInteraction
from app.services.study_effects_aliases import omitted_interactions
from app.services.study_effects_ols import ROUNDING, EffectsOLS, unsupported_term
from app.services.study_outliers import OutlierTest, OutlierUnavailableReason, study_outlier_test

STUDY_MODEL_VERSION = 5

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
    INTERACTION_NOT_ESTIMABLE = "interaction_not_estimable"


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
    model: EffectsModel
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
    omitted_interactions: tuple[EffectsOmittedInteraction, ...]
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

    def row(self, fixed: Mapping[int, Level], *, through: int | None = None) -> np.ndarray:
        """Design row with ``fixed`` variables at a level and the rest averaged equally."""

        def weight(variable: int, level: int) -> float:
            levels = self.variables[variable]
            if variable not in fixed:
                return 1 / len(levels)
            return 1.0 if levels.index(fixed[variable]) == level else 0.0

        values = [1.0]
        for term in self.terms[:through]:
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
    units: Sequence[StudyUnit], responses: Sequence[Sequence[float | None]], scale: Scale
) -> tuple[list[tuple[StudyUnit, float, int]], list[LeftOutUnit]] | Refusal:
    for unit in units:
        if not unit.replicates_declared:
            return Refusal(RefusalReason.UNDECLARED_REPLICATES, unit_id=unit.unit_id)
    used, left_out = [], []
    for unit, row in zip(units, responses, strict=True):
        values = [value for value in row if value is not None]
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
    x = _design_matrix(design, cells)
    index = unsupported_term(x, design.ends)
    if index is not None:
        return Refusal(RefusalReason.RANK_DEFICIENT, factors=design.names(design.terms[index]))
    return x


def _design_matrix(
    design: _Design, cells: list[tuple[Level, ...]], *, through: int | None = None
) -> np.ndarray:
    return np.array([design.row(dict(enumerate(cell)), through=through) for cell in cells])


def _interaction_refusal(design: _Design, cells: list[tuple[Level, ...]]) -> Refusal | None:
    first = len(design.variables)
    if first == len(design.terms):
        return None
    through = bisect_left(design.ends, len(cells))
    if through <= first or any(len(levels) < 2 for levels in design.levels):
        return Refusal(
            RefusalReason.INTERACTION_NOT_ESTIMABLE, factors=design.names(design.terms[first])
        )
    x = _design_matrix(design, cells, through=through)
    index = unsupported_term(x, design.ends[first:])
    assert index is not None
    return Refusal(
        RefusalReason.INTERACTION_NOT_ESTIMABLE, factors=design.names(design.terms[first + index])
    )


class StudyEffectsDesign:
    """Select an Effects model on the declared units, independently of any response."""

    def __init__(
        self,
        units: Sequence[StudyUnit],
        factors: Sequence[str],
        model: EffectsModel | None = None,
    ) -> None:
        self.units = sorted(units, key=lambda unit: unit.unit_id)
        names = tuple(factors)
        _check_call(self.units, names)
        full = _Design(self.units, names)
        cells = [full.values(unit) for unit in self.units]
        matrix = _model_matrix(full, cells)
        self.screening = isinstance(matrix, Refusal)
        self.suggestion: EffectsModel = (
            "main_effects" if self.screening else "two_factor_interactions"
        )
        self.model = self.suggestion if model is None else model
        self.interaction_refusal = (
            _interaction_refusal(full, cells)
            if model == "two_factor_interactions" and self.screening
            else None
        )
        self.design = (
            _Design(self.units, names, interactions=False) if self.model == "main_effects" else full
        )
        self.matrix = _model_matrix(self.design, cells) if self.model == "main_effects" else matrix
        self.cells = cells

    @cached_property
    def aliases(self) -> tuple[EffectsOmittedInteraction, ...]:
        """Report omitted terms and their design aliases for main-effects fits."""
        if self.model != "main_effects":
            return ()
        return omitted_interactions(
            self.design.factors,
            self.design.levels,
            [cell[self.design.offset :] for cell in self.cells],
            ROUNDING,
        )


def _term_tests(design: _Design, fit: EffectsOLS) -> list[TermTest]:
    tests = []
    for index, term in enumerate(design.terms):
        reduced = [0] + [
            column
            for other_index, other in enumerate(design.terms)
            if not set(term) <= set(other)
            for column in design.columns(other_index)
        ]
        columns = design.columns(index)
        sum_of_squares, f_statistic, p_value = fit.nested_test(reduced, columns)
        tests.append(
            TermTest(
                factors=design.names(term),
                sum_of_squares=sum_of_squares,
                numerator_df=len(columns),
                denominator_df=fit.df,
                f_statistic=f_statistic,
                p_value=p_value,
                resolved=p_value < fit.test_level,
            )
        )
    return tests


def _margins(
    design: _Design, fit: EffectsOLS, power: float
) -> tuple[list[LevelMean], list[Effect]]:
    margins, effects = [], []
    multiplier = fit.detectable_multiplier(power)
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
    model: EffectsModel | None = None,
) -> StudyEffects | Refusal:
    """Return the study effects model of one response, or why it gives no number.

    Use the requested model or the design's suggestion, and fit to the units with values.

    Raises:
        ValueError: no factor, a factor named twice, a repeated unit id, a unit without
            exactly one level per factor, an invalid scale, or an invalid test level or power.
        CellBudgetExceeded: the fitted design has more cells than ``max_cells`` allows.
    """
    design = StudyEffectsDesign(units, factors, model)
    return fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=test_level,
        power=power,
        max_cells=max_cells,
    )


def fit_effects_design(
    selection: StudyEffectsDesign,
    values: Sequence[Sequence[float | None]],
    scale: Scale,
    *,
    test_level: float,
    power: float,
    max_cells: int | None,
) -> StudyEffects | Refusal:
    """Fit response values supplied in the design's unit ID order."""
    scale = Scale(scale)
    if not 0 < test_level <= power < 1:
        raise ValueError("Require 0 < test level <= power < 1")
    if selection.interaction_refusal is not None:
        return selection.interaction_refusal
    design = selection.design
    responses = _responses(selection.units, values, scale)
    if isinstance(responses, Refusal):
        return responses
    used, left_out = responses
    cells = [design.values(unit) for unit, _, _ in used]
    x = _model_matrix(design, cells) if left_out else selection.matrix
    if isinstance(x, Refusal):
        return x
    if max_cells is not None and math.prod(map(len, design.levels)) > max_cells:
        raise CellBudgetExceeded
    y = np.array([response for _, response, _ in used])
    fit = EffectsOLS(x, y, log_scale=scale is Scale.LOG, test_level=test_level)
    fits = [
        UnitFit(unit.unit_id, response, count, fit.standardized(index))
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
        model=selection.model,
        scale=scale,
        comparison_family="each_effect_alone",
        test_level=test_level,
        power=power,
        screening=selection.screening,
        factors=design.factors,
        residual_sd=fit.sd,
        residual_df=fit.df,
        residual_sum_of_squares=fit.rss,
        terms=tuple(_term_tests(design, fit)),
        omitted_interactions=selection.aliases,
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
            refit_rss_without=fit.deleted_residual_sum_of_squares,
        ),
    )
