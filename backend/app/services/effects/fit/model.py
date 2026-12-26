"""Fit selected Effects models to contributing responses by ordinary least squares."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from itertools import combinations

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
from app.schemas.study_effects_screening import EffectsScreeningFit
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
    StudyUnit,
    check_study_units,
)
from app.services.effects.fit.fit_checks import study_fit_checks
from app.services.effects.fit.matrix import (
    Refusal,
    RefusalReason,
    design_matrix,
    model_matrix,
)
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.outliers import (
    OutlierUnavailableReason,
    study_outlier_test,
)
from app.services.effects.fit.predictions import EffectsPredictor, block_spread, unit_size_range
from app.services.effects.fit.refinement import UnrepresentableSum
from app.services.effects.fit.replicate_cycles import Replicates
from app.services.effects.fit.result import Scale, StudyEffects, UnitFit, response_units
from app.services.effects.fit.screening import fit_screening, screening_basis
from app.services.effects.fit.selection import StudyEffectsDesign, effects_coding_defaults
from app.services.effects.fit.split_plot import SplitPlotOLS
from app.services.effects.fit.term_tests import term_tests

INDEPENDENT_MODEL_VERSION = 42
STUDY_MODEL_VERSION = 40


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
    model_factors: Collection[str] = (),
    interaction_factors: Collection[str] = (),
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
        model_factors=model_factors,
        interaction_factors=interaction_factors,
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
    responses = response_units(selection.units, values, scale)
    if isinstance(responses, Refusal):
        return selection.deferred_interaction_refusal or responses
    used, left_out, means = responses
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
        settings = selection.settings_design
        selection = StudyEffectsDesign(
            selection.units,
            settings.factors,
            "main_effects" if isinstance(full, Refusal) else "two_factor_interactions",
            numeric_factors=[settings.factors[i - settings.offset] for i in settings.codes],
            shape=selection.shape,
            model_factors=design.factors,
        )
        design = selection.design
        x = model_matrix(design, cells) if isinstance(full, Refusal) else full
    settings = selection.settings_design
    contributing = [
        point
        for unit, point in zip(selection.units, selection.planned, strict=True)
        if unit.unit_id not in missing
    ]
    setting_cells = (
        [settings.values(*point) for point in contributing] if selection.uses_subset else cells
    )
    if isinstance(x, Refusal):
        if split is None and x.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM:
            basis = screening_basis(design, cells)
            if basis is not None:
                if max_cells is not None and basis.shape[1] > max_cells:
                    raise CellBudgetExceeded
                aliases = selection.aliases(setting_cells, None)
                if isinstance(aliases, Refusal):
                    return aliases
                assert means is not None
                return fit_screening(
                    design,
                    basis,
                    means.centered,
                    model=selection.model,
                    model_version=INDEPENDENT_MODEL_VERSION,
                    scale=scale.value,
                    test_level=test_level,
                    omitted_interactions=aliases.interactions,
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
    aliases = selection.aliases(setting_cells, x)
    if isinstance(aliases, Refusal):
        return aliases
    declared, max_contrasts = comparisons.reserve(design, max_contrasts)
    assert means is not None
    try:
        split_fit = (
            SplitPlotOLS(
                x,
                means.centered,
                split,
                origin=means.origin,
                log_scale=scale is Scale.LOG,
                test_level=test_level,
                means=means,
            )
            if split is not None
            else None
        )
        fit = split_fit or EffectsOLS(
            x,
            means.centered,
            origin=means.origin,
            log_scale=scale is Scale.LOG,
            test_level=test_level,
            means=means,
            replicates=Replicates(means, setting_cells, settings.offset),
        )
        tests = (
            term_tests(
                design,
                split_fit.sub,
                whole=split_fit.whole,
                whole_factors=split_fit.layout.whole_factors,
            )
            if split_fit
            else term_tests(design, fit)
        )
    except (UnrepresentableSum, OverflowError):
        return Refusal(RefusalReason.NON_FINITE_RESPONSE)
    contrast_fit = split_fit.contrast_fit if split_fit is not None else None

    def refit_rss_without(index: int) -> float:
        # The omitted reading can set the origin. Recreate the differences from the
        # supplied readings, since stored unit means may have lost a fractional step.
        removed = used[index][0].unit_id
        remaining = response_units(
            selection.units,
            [
                () if unit.unit_id == removed else row
                for unit, row in zip(selection.units, values, strict=True)
            ],
            scale,
        )
        assert not isinstance(remaining, Refusal)
        _, _, retained = remaining
        assert retained is not None
        points = setting_cells[:index] + setting_cells[index + 1 :]
        return fit.deleted_residual_sum_of_squares(
            index, Replicates(retained, points, settings.offset)
        )

    try:
        comparisons_result = fitted_margins(
            design,
            fit,
            power,
            cells,
            comparisons,
            declared=declared,
            max_contrasts=max_contrasts,
            contrast_fit=contrast_fit,
        )
        if isinstance(comparisons_result, Refusal):
            return comparisons_result
        margins, effects, best_levels = comparisons_result
        if fit.log_scale and design.blocked:
            # The ratio of the extreme blocks can overflow even when every ratio
            # to the reference block is finite.
            block_spread(settings, fit)
        fits = [
            UnitFit(
                unit.unit_id,
                response,
                count,
                fit.standardized(index) if split_fit is None else None,
            )
            for index, (unit, response, count) in enumerate(used)
        ]
        cell_means, interaction_means = fitted_cell_means(design, fit, cells, pairs)
        verdicts = (
            judge_equivalence(
                design,
                fit,
                equivalence,
                [unit.levels for unit in selection.units if not unit.center],
                contrast_fit,
            )
            if equivalence
            else []
        )
        fit_checks, warnings = (
            _split_plot_checks()
            if split_fit
            else study_fit_checks(
                fit,
                settings,
                setting_cells,
                all_numeric_coded=all(
                    isinstance(settings.coding.get(name), EffectsNumericCoding)
                    for name in declared_numeric
                ),
                two_factor_matrix=lambda: (
                    x
                    if design is selection.full_design
                    else design_matrix(selection.full_design, cells)
                ),
            )
        )
        outlier_test = (
            OutlierUnavailableReason.SPLIT_PLOT
            if split_fit
            else study_outlier_test(
                ((unit.unit_id, unit.standardised_residual) for unit in fits),
                residual_df=fit.df,
                residual_sum_of_squares=fit.rss,
                significance_level=test_level,
                refit_rss_without=refit_rss_without,
            )
        )
    except (UnrepresentableSum, OverflowError):
        return Refusal(RefusalReason.NON_FINITE_RESPONSE)
    return StudyEffects(
        model_version=STUDY_MODEL_VERSION if split_fit else INDEPENDENT_MODEL_VERSION,
        model=selection.model,
        scale=scale,
        test_level=test_level,
        power=power,
        screening=screening,
        factors=design.factors,
        setting_factors=settings.factors,
        factor_coding=settings.coding,
        design_points=tuple(
            EffectsDesignPoint(
                unit_id=unit.unit_id,
                block=block,
                center=unit.center,
                levels=list(levels),
                coded=settings.coded_point(levels),
                whole_plot_label=unit.whole_plot_label,
            )
            for unit, (block, levels) in zip(selection.units, selection.planned, strict=True)
        ),
        residual_sd=fit.sd,
        residual_df=fit.df,
        residual_sum_of_squares=fit.rss,
        terms=tests,
        omitted_interactions=aliases.interactions,
        omitted_main_effects=aliases.mains,
        cells=cell_means,
        interaction_means=interaction_means,
        margins=tuple(margins),
        effects=tuple(effects),
        best_levels=best_levels,
        equivalence=verdicts,
        units=tuple(fits),
        left_out=tuple(left_out),
        outlier_test=outlier_test,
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
            settings,
            fit,
            contributing,
            runs_per_unit=unit_size_range([unit.value_count for unit in fits]),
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
