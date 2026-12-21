"""Select study effects terms on declared units and fit responses by ordinary least squares."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from decimal import Decimal, localcontext
from itertools import combinations

import numpy as np

from app.core.study_levels import FactorStratum
from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import (
    EffectsDesignPoint,
    EffectsFitCheck,
    EffectsFitChecks,
    EffectsNumericCoding,
    FitWarning,
)
from app.schemas.study_effects_anova import EffectsWholePlotError
from app.schemas.study_effects_screening import EffectsOmittedInteraction, EffectsScreeningFit
from app.services.effects.fit.aliases import omitted_interactions
from app.services.effects.fit.canonical import canonical_analysis
from app.services.effects.fit.cell_means import fitted_cell_means
from app.services.effects.fit.contrasts import (
    ComparisonPlan,
    EquivalenceContrast,
    fitted_margins,
    judge_equivalence,
)
from app.services.effects.fit.design import (
    CellBudgetExceeded,
    EffectsDesign,
    EffectsDesignShape,
    Level,
    StudyUnit,
    check_study_units,
    effects_design_shape,
    numeric_coding_from_design,
)
from app.services.effects.fit.fit_checks import study_fit_checks
from app.services.effects.fit.matrix import (
    Refusal,
    RefusalReason,
    design_matrix,
    interaction_refusal,
    model_matrix,
)
from app.services.effects.fit.ols import EffectsOLS, response_origin, term_tests
from app.services.effects.fit.outliers import (
    OutlierUnavailableReason,
    study_outlier_test,
)
from app.services.effects.fit.predictions import EffectsPredictor
from app.services.effects.fit.result import LeftOutReason, LeftOutUnit, Scale, StudyEffects, UnitFit
from app.services.effects.fit.screening import fit_screening, screening_basis
from app.services.effects.fit.split_plot import SplitPlot, SplitPlotOLS

INDEPENDENT_MODEL_VERSION = 36
STUDY_MODEL_VERSION = 37


def _responses(
    units: Sequence[StudyUnit], responses: Sequence[Sequence[float | None]], scale: Scale
) -> tuple[list[tuple[StudyUnit, float, int]], list[LeftOutUnit], np.ndarray, float] | Refusal:
    for unit in units:
        if not unit.replicates_declared:
            return Refusal(RefusalReason.UNDECLARED_REPLICATES, unit_id=unit.unit_id)
    kept, left_out, groups = [], [], []
    for unit, row in zip(units, responses, strict=True):
        values = [value for value in row if value is not None]
        if not all(map(math.isfinite, values)):
            return Refusal(RefusalReason.NON_FINITE_RESPONSE, unit_id=unit.unit_id)
        if scale is Scale.LOG and any(value <= 0 for value in values):
            return Refusal(RefusalReason.NON_POSITIVE_RESPONSE, unit_id=unit.unit_id)
        if not values:
            left_out.append(LeftOutUnit(unit.unit_id, LeftOutReason.MISSING_RESPONSE))
            continue
        groups.append(values)
        kept.append(unit)
    if not groups:
        return [], left_out, np.empty(0), 0.0
    if scale is Scale.LOG:
        # Group first: an extreme replicate must not move the origin when the
        # unit mean is unchanged. Keep the low bits of differences of large logs.
        with localcontext(prec=50):
            means = [
                sum((Decimal.from_float(v).ln() for v in group), Decimal(0)) / len(group)
                for group in groups
            ]
            # Drop guard digits so equivalent geometric means do not acquire
            # variance from the final rounding of the individual logarithms.
            means = [value.quantize(Decimal("1e-40")) for value in means]
            reference = max(min(means), min(Decimal(0), max(means)))
            centered = [float(value - reference) for value in means]
            origin = float(reference)
            reported = list(map(float, means))
    else:
        origin = response_origin(np.concatenate(groups))
        # A group mean can lose a fractional step if rounded at the original level.
        centered = [math.fsum(v - origin for v in group) / len(group) for group in groups]
        reported = [math.fsum(group) / len(group) for group in groups]
    used = [
        (unit, value, len(group)) for unit, value, group in zip(kept, reported, groups, strict=True)
    ]
    return used, left_out, np.array(centered), origin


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
        factor_strata: Mapping[str, FactorStratum] | None = None,
    ) -> None:
        self.units = sorted(units, key=lambda unit: unit.unit_id)
        names = tuple(factors)
        split = factor_strata is not None or any(
            unit.whole_plot_label is not None for unit in self.units
        )
        check_study_units(self.units, names)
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
            if not split and (self.screening or self.shape.definitive_screening)
            else "two_factor_interactions"
        )
        quadratic = None
        quadratic_matrix = matrix
        if model == "full_quadratic" or (
            not split and model is None and numeric_factors and self.shape.response_surface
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
        if not split and model == "two_factor_interactions" and isinstance(matrix, Refusal):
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
        self.split_plot = (
            SplitPlot.validate(
                self.design,
                factor_strata or {},
                [unit.whole_plot_label for unit in self.units],
                [levels for _, levels in self.planned],
                [unit.unit_id for unit in self.units],
            )
            if split
            else None
        )
        if split:
            self.screening = False
            if self.model == "full_quadratic" and (
                isinstance(matrix, Refusal) or not self.design.codes
            ):
                self.matrix = Refusal(RefusalReason.SPLIT_PLOT_QUADRATIC_NOT_ESTIMABLE)

    @property
    def estimability_refused(self) -> bool:
        """Whether the selected model cannot be estimated on the planned points."""
        return isinstance(self.matrix, Refusal) and self.matrix.reason in (
            RefusalReason.EMPTY_CELL,
            RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM,
            RefusalReason.RANK_DEFICIENT,
        )

    def aliases(
        self, cells: list[tuple[Level, ...]], matrix: np.ndarray | None
    ) -> tuple[EffectsOmittedInteraction, ...]:
        """Compare omitted interactions on planned and contributing units."""
        if self.model != "main_effects":
            return ()
        return omitted_interactions(self.design, self.cells, cells, matrix)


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
    factor_strata: Mapping[str, FactorStratum] | None = None,
) -> StudyEffects | EffectsScreeningFit | Refusal:
    """Return the study effects model of one response, or why it gives no number.

    Use the requested model or the design's suggestion, and fit to the units with values.

    Raises:
        ValueError: no factor, a factor named twice, a repeated unit id, a unit without
            exactly one level per factor, an invalid scale, or an invalid test level or power.
        CellBudgetExceeded: cells and contrasts exceed ``max_cells``.
    """
    check_study_units(units, tuple(factors))
    shape, numeric = effects_coding_defaults(units, factors, declared_numeric, model)
    design = StudyEffectsDesign(
        units,
        factors,
        model,
        numeric_factors=numeric,
        shape=shape,
        factor_strata=factor_strata or None,
    )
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
    split = selection.split_plot
    if isinstance(split, Refusal):
        return split
    if selection.interaction_refusal is not None:
        return selection.interaction_refusal
    design = selection.design
    responses = _responses(selection.units, values, scale)
    if isinstance(responses, Refusal):
        return selection.deferred_interaction_refusal or responses
    used, left_out, y, origin = responses
    if split is not None and left_out:
        return Refusal(RefusalReason.SPLIT_PLOT_MISSING_UNIT, unit_id=left_out[0].unit_id)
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
        if split is None and x.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM:
            basis = screening_basis(design, cells)
            if basis is not None:
                if max_cells is not None and basis.shape[1] > max_cells:
                    raise CellBudgetExceeded
                return fit_screening(
                    design,
                    basis,
                    y,
                    model=selection.model,
                    model_version=INDEPENDENT_MODEL_VERSION,
                    scale=scale.value,
                    test_level=test_level,
                    omitted_interactions=selection.aliases(cells, None),
                    planned_units=len(selection.units),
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
    split_fit = (
        SplitPlotOLS(
            x, y, split, origin=origin, log_scale=scale is Scale.LOG, test_level=test_level
        )
        if split is not None
        else None
    )
    fit = split_fit or EffectsOLS(
        x, y, origin=origin, log_scale=scale is Scale.LOG, test_level=test_level
    )
    contrast_fit = split_fit.contrast_fit if split_fit is not None else None
    comparisons_result = fitted_margins(
        design,
        fit,
        power,
        cells,
        comparisons,
        max_contrasts=max_contrasts,
        contrast_fit=contrast_fit,
    )
    if isinstance(comparisons_result, Refusal):
        return comparisons_result
    margins, effects, best_levels = comparisons_result
    fits = [
        UnitFit(
            unit.unit_id, response, count, fit.standardized(index) if split_fit is None else None
        )
        for index, (unit, response, count) in enumerate(used)
    ]
    cell_means, interaction_means = fitted_cell_means(design, fit, cells, pairs)
    fit_checks, warnings = (
        _split_plot_checks()
        if split_fit
        else study_fit_checks(
            fit,
            design,
            cells,
            all_numeric_coded=all(
                isinstance(design.coding.get(name), EffectsNumericCoding)
                for name in declared_numeric
            ),
            two_factor_matrix=lambda: (
                x
                if design is selection.full_design
                else design_matrix(selection.full_design, cells)
            ),
        )
    )
    return StudyEffects(
        model_version=STUDY_MODEL_VERSION if split_fit else INDEPENDENT_MODEL_VERSION,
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
                whole_plot_label=unit.whole_plot_label,
            )
            for unit, (block, levels) in zip(selection.units, selection.planned, strict=True)
        ),
        residual_sd=fit.sd,
        residual_df=fit.df,
        residual_sum_of_squares=fit.rss,
        terms=term_tests(
            design, fit, whole=split_fit.whole, whole_factors=split_fit.layout.whole_factors
        )
        if split_fit
        else term_tests(design, fit),
        omitted_interactions=selection.aliases(cells, x),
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
            contrast_fit,
        )
        if equivalence
        else [],
        units=tuple(fits),
        left_out=tuple(left_out),
        outlier_test=OutlierUnavailableReason.SPLIT_PLOT
        if split_fit
        else study_outlier_test(
            ((unit.unit_id, unit.standardised_residual) for unit in fits),
            residual_df=fit.df,
            residual_sum_of_squares=fit.rss,
            significance_level=test_level,
            refit_rss_without=fit.deleted_residual_sum_of_squares,
        ),
        fit_checks=fit_checks,
        canonical_analysis=(
            canonical_analysis(
                design, fit.beta, [cell.levels for cell in cell_means], floor=fit.floor
            )
            if selection.model == "full_quadratic" and split_fit is None
            else None
        ),
        warnings=warnings,
        predictor=None
        if split_fit
        else EffectsPredictor(
            design,
            fit,
            [
                point
                for unit, point in zip(selection.units, selection.planned, strict=True)
                if unit.unit_id not in missing
            ],
        ),
        whole_plot_error=EffectsWholePlotError(
            sum_of_squares=split_fit.whole.rss, df=split_fit.whole.df
        )
        if split_fit
        else None,
    )


def _split_plot_checks() -> tuple[EffectsFitChecks, list[FitWarning]]:
    unavailable = EffectsFitCheck(reason="split_plot")
    return EffectsFitChecks(
        pure_error=unavailable, lack_of_fit=unavailable, curvature=unavailable
    ), []
