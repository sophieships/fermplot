"""The analysis scale, fitted response and units reported by Effects."""

from dataclasses import dataclass, field
from enum import StrEnum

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
from app.schemas.study_effects_screening import EffectsOmittedInteraction
from app.services.effects.fit.cell_means import CellMean
from app.services.effects.fit.contrasts import Effect, LevelMean
from app.services.effects.fit.ols import TermTest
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
    predictor: EffectsPredictor | None = field(repr=False, compare=False)
    whole_plot_error: EffectsWholePlotError | None = None
