"""Select study effects terms on declared units and fit responses by ordinary least squares."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import combinations

import numpy as np

from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import (
    EffectsCanonicalAnalysis,
    EffectsCategoricalCoding,
    EffectsDesignPoint,
    EffectsEquivalence,
    EffectsFitChecks,
    EffectsNumericCoding,
    FitWarning,
)
from app.schemas.study_effects_screening import EffectsOmittedInteraction, EffectsScreeningFit
from app.services.study_effects_aliases import omitted_interactions
from app.services.study_effects_canonical import canonical_analysis
from app.services.study_effects_cell_means import CellMean, fitted_cell_means
from app.services.study_effects_contrasts import (
    ComparisonPlan,
    Effect,
    EquivalenceContrast,
    LevelMean,
    fitted_margins,
    judge_equivalence,
)
from app.services.study_effects_design import (
    CellBudgetExceeded,
    EffectsDesign,
    EffectsDesignShape,
    Level,
    effects_design_shape,
    numeric_coding_from_design,
)
from app.services.study_effects_fit_checks import study_fit_checks
from app.services.study_effects_matrix import (
    Refusal,
    RefusalReason,
    design_matrix,
    interaction_refusal,
    model_matrix,
)
from app.services.study_effects_ols import ROUNDING, EffectsOLS, TermTest, term_tests
from app.services.study_effects_predictions import EffectsPredictor
from app.services.study_effects_screening import fit_screening, screening_basis
from app.services.study_outliers import OutlierTest, OutlierUnavailableReason, study_outlier_test

STUDY_MODEL_VERSION = 17


class Scale(StrEnum):
    """The scale a response is declared on before any fit; never chosen from one."""

    RAW = "raw"
    LOG = "log"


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
    center: bool = False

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
    test_level: float
    power: float
    screening: bool
    factors: tuple[str, ...]
    factor_coding: dict[str, EffectsNumericCoding | EffectsCategoricalCoding]
    design_points: tuple[EffectsDesignPoint, ...]
    residual_sd: float
    residual_df: int
    residual_sum_of_squares: float
    terms: tuple[TermTest, ...]
    omitted_interactions: tuple[EffectsOmittedInteraction, ...]
    cells: tuple[CellMean, ...]
    interaction_means: dict[tuple[str, str], tuple[CellMean, ...]]
    margins: tuple[LevelMean, ...]
    effects: tuple[Effect, ...]
    best_levels: dict[str, str]
    equivalence: list[EffectsEquivalence]
    units: tuple[UnitFit, ...]
    left_out: tuple[LeftOutUnit, ...]
    outlier_test: OutlierTest | OutlierUnavailableReason
    fit_checks: EffectsFitChecks
    canonical_analysis: EffectsCanonicalAnalysis | None
    warnings: list[FitWarning]
    predictor: EffectsPredictor = field(repr=False, compare=False)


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


class StudyEffectsDesign:
    """Select an Effects model on the declared units, independently of any response."""

    def __init__(
        self,
        units: Sequence[StudyUnit],
        factors: Sequence[str],
        model: EffectsModel | None = None,
        *,
        numeric_factors: Collection[str] = (),
        shape: EffectsDesignShape | None = None,
    ) -> None:
        self.units = sorted(units, key=lambda unit: unit.unit_id)
        names = tuple(factors)
        _check_call(self.units, names)
        self.planned = [
            (unit.block, tuple(unit.levels[name] for name in names)) for unit in self.units
        ]
        self.shape = (
            shape
            if shape is not None
            else effects_design_shape(
                names, [levels for _, levels in self.planned], numeric_factors
            )
        )
        basis = self.shape.factorial_levels
        full = EffectsDesign(self.planned, names, numeric_factors, factorial_levels=basis)
        self.full_design = full
        cells = [full.values(block, levels) for block, levels in self.planned]
        matrix = model_matrix(full, cells)
        self.screening = isinstance(matrix, Refusal)
        self.suggestion: EffectsModel = (
            "main_effects"
            if self.screening or self.shape.definitive_screening
            else "two_factor_interactions"
        )
        quadratic = None
        quadratic_matrix = matrix
        if model == "full_quadratic" or (
            model is None and numeric_factors and self.shape.response_surface
        ):
            quadratic = EffectsDesign(
                self.planned, names, numeric_factors, quadratic=True, factorial_levels=basis
            )
            quadratic_matrix = model_matrix(quadratic, cells)
            if not isinstance(quadratic_matrix, Refusal):
                self.suggestion = "full_quadratic"
        self.model = self.suggestion if model is None else model
        self.default_quadratic = model is None and self.model == "full_quadratic"
        self.interaction_refusal: Refusal | None = None
        self.deferred_interaction_refusal: Refusal | None = None
        if model == "two_factor_interactions" and isinstance(matrix, Refusal):
            refusal = interaction_refusal(full, cells)
            if (
                matrix.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM
                and screening_basis(full, cells) is not None
            ):
                self.deferred_interaction_refusal = refusal
            else:
                self.interaction_refusal = refusal
        self.design = full
        if self.model == "main_effects":
            self.design = EffectsDesign(
                self.planned, names, numeric_factors, interactions=False, factorial_levels=basis
            )
            matrix = model_matrix(self.design, cells)
        elif self.model == "full_quadratic":
            assert quadratic is not None
            self.design = quadratic
            matrix = quadratic_matrix
        self.matrix = matrix
        self.cells = cells

    @property
    def estimability_refused(self) -> bool:
        """Whether the selected model cannot be estimated on the planned points."""
        return isinstance(self.matrix, Refusal) and self.matrix.reason in (
            RefusalReason.EMPTY_CELL,
            RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM,
            RefusalReason.RANK_DEFICIENT,
        )

    def aliases(self, cells: Sequence[tuple[Level, ...]]) -> tuple[EffectsOmittedInteraction, ...]:
        """Report aliases on the fitted cells of a main-effects model."""
        if self.model != "main_effects":
            return ()
        return omitted_interactions(
            self.design.factors,
            self.design.levels,
            [cell[self.design.offset :] for cell in cells],
            ROUNDING,
            codes={index - self.design.offset: codes for index, codes in self.design.codes.items()},
            centers={
                index: coding.center
                for index, coding in enumerate(self.design.coding.values())
                if isinstance(coding, EffectsNumericCoding)
            },
        )


def effects_coding_defaults(
    units: Sequence[StudyUnit],
    names: Sequence[str],
    numeric: Collection[str],
    model: EffectsModel | None,
) -> tuple[EffectsDesignShape, frozenset[str]]:
    """Identify the planned quantitative layout and choose default factor codings."""
    units = [unit for unit in units if all(name in unit.levels for name in names)]
    points = [tuple(unit.levels[name] for name in names) for unit in units]
    shape = effects_design_shape(names, points, numeric)
    if shape.response_surface or shape.definitive_screening:
        return shape, frozenset(numeric)
    non_center = [point for unit, point in zip(units, points, strict=True) if not unit.center]
    grid = [set(levels) for levels in zip(*non_center, strict=True)]

    def categorical_refused() -> bool:
        admitted = [
            unit
            for unit, point in zip(units, points, strict=True)
            if not unit.center
            or all(level in allowed for level, allowed in zip(point, grid, strict=True))
        ]
        return StudyEffectsDesign(admitted, names, model).estimability_refused

    return shape, numeric_coding_from_design(
        names, non_center, numeric, categorical_refused=categorical_refused
    )


def fit_study_effects(
    units: Sequence[StudyUnit],
    factors: Sequence[str],
    scale: Scale,
    *,
    test_level: float,
    power: float,
    max_cells: int | None = None,
    model: EffectsModel | None = None,
    declared_numeric: Collection[str] = (),
    comparisons: ComparisonPlan = ComparisonPlan(),
) -> StudyEffects | EffectsScreeningFit | Refusal:
    """Return the study effects model of one response, or why it gives no number.

    Use the requested model or the design's suggestion, and fit to the units with values.

    Raises:
        ValueError: no factor, a factor named twice, a repeated unit id, a unit without
            exactly one level per factor, an invalid scale, or an invalid test level or power.
        CellBudgetExceeded: cells and contrasts exceed ``max_cells``.
    """
    _check_call(units, tuple(factors))
    shape, numeric = effects_coding_defaults(units, factors, declared_numeric, model)
    design = StudyEffectsDesign(units, factors, model, numeric_factors=numeric, shape=shape)
    return fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=test_level,
        power=power,
        max_cells=max_cells,
        declared_numeric=declared_numeric,
        comparisons=comparisons,
    )


def fit_effects_design(
    selection: StudyEffectsDesign,
    values: Sequence[Sequence[float | None]],
    scale: Scale,
    *,
    test_level: float,
    power: float,
    max_cells: int | None,
    declared_numeric: Collection[str],
    equivalence: Sequence[EquivalenceContrast] = (),
    comparisons: ComparisonPlan = ComparisonPlan(),
) -> StudyEffects | EffectsScreeningFit | Refusal:
    """Fit response values supplied in the design's unit ID order."""
    scale = Scale(scale)
    if not 0 < test_level <= power < 1:
        raise ValueError("Require 0 < test level <= power < 1")
    if selection.interaction_refusal is not None:
        return selection.interaction_refusal
    design = selection.design
    responses = _responses(selection.units, values, scale)
    if isinstance(responses, Refusal):
        return selection.deferred_interaction_refusal or responses
    used, left_out = responses
    missing = {unit.unit_id for unit in left_out}
    cells = [
        cell
        for unit, cell in zip(selection.units, selection.cells, strict=True)
        if unit.unit_id not in missing
    ]
    x = model_matrix(design, cells) if left_out else selection.matrix
    if left_out and isinstance(x, Refusal) and selection.default_quadratic:
        full = model_matrix(selection.full_design, cells)
        selection = StudyEffectsDesign(
            selection.units,
            design.factors,
            "main_effects" if isinstance(full, Refusal) else "two_factor_interactions",
            numeric_factors=[design.factors[i - design.offset] for i in design.codes],
            shape=selection.shape,
        )
        design = selection.design
        x = model_matrix(design, cells) if isinstance(full, Refusal) else full
    if isinstance(x, Refusal):
        if x.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM:
            basis = screening_basis(design, cells)
            if basis is not None:
                if max_cells is not None and basis.shape[1] > max_cells:
                    raise CellBudgetExceeded
                return fit_screening(
                    design,
                    basis,
                    np.array([response for _, response, _ in used]),
                    model=selection.model,
                    model_version=STUDY_MODEL_VERSION,
                    scale=scale.value,
                    test_level=test_level,
                    omitted_interactions=selection.aliases(cells),
                )
        return selection.deferred_interaction_refusal or x
    screening = selection.screening
    if left_out and not screening and design is not selection.full_design:
        screening = isinstance(model_matrix(selection.full_design, cells), Refusal)
    categorical = design.categorical
    pairs = [
        pair
        for pair in combinations(range(design.offset, len(design.variables)), 2)
        if pair != categorical
    ]
    max_contrasts = None
    if max_cells is not None:
        max_contrasts = max_cells - sum(
            math.prod(len(design.variables[i]) for i in variables)
            for variables in (categorical, *pairs)
        )
        if max_contrasts < 0:
            raise CellBudgetExceeded
    y = np.array([response for _, response, _ in used])
    fit = EffectsOLS(x, y, log_scale=scale is Scale.LOG, test_level=test_level)
    margins, effects, best_levels = fitted_margins(
        design, fit, power, cells, comparisons, max_contrasts=max_contrasts
    )
    fits = [
        UnitFit(unit.unit_id, response, count, fit.standardized(index))
        for index, (unit, response, count) in enumerate(used)
    ]
    cell_means = fitted_cell_means(design, fit, cells, categorical)
    interaction_means = {
        (design.factors[a - design.offset], design.factors[b - design.offset]): fitted_cell_means(
            design, fit, cells, (a, b)
        )
        for a, b in pairs
    }
    fit_checks, warnings = study_fit_checks(
        fit,
        design,
        cells,
        all_numeric_coded=all(
            isinstance(design.coding.get(name), EffectsNumericCoding) for name in declared_numeric
        ),
        two_factor_matrix=lambda: (
            x if design is selection.full_design else design_matrix(selection.full_design, cells)
        ),
    )
    return StudyEffects(
        model_version=STUDY_MODEL_VERSION,
        model=selection.model,
        scale=scale,
        test_level=test_level,
        power=power,
        screening=screening,
        factors=design.factors,
        factor_coding=design.coding,
        design_points=tuple(
            EffectsDesignPoint(
                unit_id=unit.unit_id,
                block=block,
                center=unit.center,
                levels=list(levels),
                coded=design.coded_point(levels),
            )
            for unit, (block, levels) in zip(selection.units, selection.planned, strict=True)
        ),
        residual_sd=fit.sd,
        residual_df=fit.df,
        residual_sum_of_squares=fit.rss,
        terms=term_tests(design, fit),
        omitted_interactions=selection.aliases(cells),
        cells=cell_means,
        interaction_means=interaction_means,
        margins=tuple(margins),
        effects=tuple(effects),
        best_levels=best_levels,
        equivalence=judge_equivalence(
            design,
            fit,
            equivalence,
            [unit.levels for unit in selection.units if not unit.center],
        )
        if equivalence
        else [],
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
        fit_checks=fit_checks,
        canonical_analysis=(
            canonical_analysis(design, fit.beta, [cell.levels for cell in cell_means])
            if selection.model == "full_quadratic"
            else None
        ),
        warnings=warnings,
        predictor=EffectsPredictor(
            design,
            fit,
            [
                point
                for unit, point in zip(selection.units, selection.planned, strict=True)
                if unit.unit_id not in missing
            ],
        ),
    )
