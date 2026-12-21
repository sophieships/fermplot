"""The analysis scale, fitted response and units reported by Effects."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from enum import StrEnum

import numpy as np

from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import (
    EffectsCategoricalCoding,
    EffectsDesignPoint,
    EffectsEquivalence,
    EffectsFitChecks,
    EffectsNumericCoding,
    FitWarning,
)
from app.schemas.study_effects_anova import EffectsWholePlotError
from app.schemas.study_effects_candidates import EffectsCanonicalAnalysis
from app.schemas.study_effects_screening import EffectsOmittedInteraction, EffectsOmittedMainEffect
from app.services.effects.fit.cell_means import CellMean
from app.services.effects.fit.contrasts import Effect, LevelMean
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.ols import TermTest, response_origin
from app.services.effects.fit.outliers import OutlierTest, OutlierUnavailableReason
from app.services.effects.fit.predictions import EffectsPredictor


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
) -> tuple[list[tuple[StudyUnit, float, int]], list[LeftOutUnit], np.ndarray, float] | Refusal:
    """Keep reported unit means and center the fit inputs before rounding them."""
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
    omitted_interactions: tuple[EffectsOmittedInteraction, ...]
    omitted_main_effects: tuple[EffectsOmittedMainEffect, ...]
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
    predictor: EffectsPredictor | None = field(repr=False, compare=False)
    whole_plot_error: EffectsWholePlotError | None = None
