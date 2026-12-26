"""Fit experiment effects and compute predictions."""

from app.services.effects.fit.candidates import report_candidates, searched_limit_ids
from app.services.effects.fit.contrasts import ComparisonPlan, EquivalenceContrast
from app.services.effects.fit.critical_values import ComparisonValueCache
from app.services.effects.fit.design import (
    CellBudgetExceeded,
    EffectsDesign,
    EffectsDesignShape,
    StudyUnit,
    coded_value,
)
from app.services.effects.fit.equipment import check_equipment_setting, search_equipment_grid
from app.services.effects.fit.matrix import Refusal
from app.services.effects.fit.model import (
    INDEPENDENT_MODEL_VERSION,
    STUDY_MODEL_VERSION,
    fit_effects_design,
    fit_study_effects,
)
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.optimum import ResponseConstraint, supports_optimum_search
from app.services.effects.fit.payload import fit_payload, refusal_payload
from app.services.effects.fit.prediction_read import named_prediction, setting_values
from app.services.effects.fit.predictions import (
    TOLERANCE,
    EffectsPredictor,
    fitted_grid,
    unit_size_range,
)
from app.services.effects.fit.recorded import reported_mean
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign, effects_coding_defaults

__all__ = [
    "CellBudgetExceeded",
    "ComparisonPlan",
    "ComparisonValueCache",
    "EffectsDesign",
    "EffectsDesignShape",
    "EffectsOLS",
    "EffectsPredictor",
    "EquivalenceContrast",
    "INDEPENDENT_MODEL_VERSION",
    "Refusal",
    "ResponseConstraint",
    "STUDY_MODEL_VERSION",
    "Scale",
    "StudyEffects",
    "StudyEffectsDesign",
    "StudyUnit",
    "TOLERANCE",
    "check_equipment_setting",
    "coded_value",
    "effects_coding_defaults",
    "fit_effects_design",
    "fit_payload",
    "fit_study_effects",
    "fitted_grid",
    "named_prediction",
    "refusal_payload",
    "report_candidates",
    "reported_mean",
    "search_equipment_grid",
    "searched_limit_ids",
    "setting_values",
    "supports_optimum_search",
    "unit_size_range",
]
