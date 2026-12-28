"""The analysis scale, fitted response and units reported by Effects."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import (
    EffectsCategoricalCoding,
    EffectsDesignPoint,
    EffectsEquivalence,
    EffectsFitChecks,
    EffectsNumericCoding,
    EffectsRankingLimits,
    FitWarning,
)
from app.schemas.study_effects_anova import EffectsWholePlotError
from app.schemas.study_effects_candidates import EffectsCanonicalAnalysis
from app.schemas.study_effects_screening import (
    EffectsOmittedInteraction,
    EffectsOmittedMainEffect,
    EffectsOmittedSquare,
)
from app.services.effects.fit.cell_means import CellMean
from app.services.effects.fit.contrasts import Effect, LevelMean
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.level_sensitivity import LevelSensitivity
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.measurements import UnitMeans
from app.services.effects.fit.outliers import OutlierTest, OutlierUnavailableReason
from app.services.effects.fit.predictions import EffectsPredictor
from app.services.effects.fit.term_tests import TermTest


class Scale(StrEnum):
    """The scale a response is declared on before any fit; never chosen from one."""

    RAW = "raw"
    LOG = "log"


class LeftOutReason(StrEnum):
    """Why a unit of the study is not in the fit."""

    MISSING_RESPONSE = "missing_response"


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


def response_units(
    units: Sequence[StudyUnit], responses: Sequence[Sequence[float | None]], scale: Scale
) -> tuple[list[tuple[StudyUnit, float, int]], list[LeftOutUnit], UnitMeans | None] | Refusal:
    """Keep reported unit means and center the fit inputs before rounding them."""
    for unit in units:
        if not unit.replicates_declared:
            return Refusal(RefusalReason.UNDECLARED_REPLICATES, unit_id=unit.unit_id)
    kept, left_out, groups = [], [], []
    for unit, row in zip(units, responses, strict=True):
        values = [float(value) for value in row if value is not None]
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
        return [], left_out, None
    means = UnitMeans(groups, log_scale=scale is Scale.LOG)
    used = [
        (unit, value, len(group))
        for unit, value, group in zip(kept, means.reported, groups, strict=True)
    ]
    return used, left_out, means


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
    setting_factors: tuple[str, ...]
    factor_coding: dict[str, EffectsNumericCoding | EffectsCategoricalCoding]
    design_points: tuple[EffectsDesignPoint, ...]
    residual_sd: float
    residual_df: int
    residual_sum_of_squares: float
    terms: tuple[TermTest, ...]
    level_sensitivity: LevelSensitivity
    omitted_interactions: tuple[EffectsOmittedInteraction, ...]
    omitted_main_effects: tuple[EffectsOmittedMainEffect, ...]
    omitted_squares: tuple[EffectsOmittedSquare, ...]
    cells: tuple[CellMean, ...]
    interaction_means: dict[tuple[str, str], tuple[CellMean, ...]]
    margins: tuple[LevelMean, ...]
    effects: tuple[Effect, ...]
    best_levels: dict[str, str]
    ranking_limits: dict[str, EffectsRankingLimits]
    equivalence: list[EffectsEquivalence]
    units: tuple[UnitFit, ...]
    left_out: tuple[LeftOutUnit, ...]
    outlier_test: OutlierTest | OutlierUnavailableReason
    fit_checks: EffectsFitChecks
    canonical_analysis: EffectsCanonicalAnalysis | None
    warnings: list[FitWarning]
    predictor: EffectsPredictor | None = field(repr=False, compare=False)
    whole_plot_error: EffectsWholePlotError | None = None
