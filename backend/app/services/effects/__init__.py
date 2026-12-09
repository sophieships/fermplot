"""Fit, read, and retain experiment effects."""

from importlib import import_module

from app.services.effects.contrasts import ComparisonPlan
from app.services.effects.matrix import Refusal
from app.services.effects.model import (
    STUDY_MODEL_VERSION,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    effects_coding_defaults,
    fit_effects_design,
    fit_study_effects,
)
from app.services.effects.ols import EffectsOLS

_DATABASE_EXPORTS = {
    "EffectsInputs": "inputs",
    "PreparedEffects": "captures",
    "capture_effects": "captures",
    "capture_revision_effects": "captures",
    "effects_capture_read": "captures",
    "fit_effects": "inputs",
    "load_effects_inputs": "inputs",
    "predict_effects": "inputs",
    "prepare_effects": "captures",
    "prepare_revision_effects": "captures",
    "read_effects_suggestions": "queries",
}

__all__ = [
    "ComparisonPlan",
    "EffectsInputs",
    "EffectsOLS",
    "PreparedEffects",
    "Refusal",
    "STUDY_MODEL_VERSION",
    "Scale",
    "StudyEffects",
    "StudyEffectsDesign",
    "StudyUnit",
    "capture_effects",
    "capture_revision_effects",
    "effects_capture_read",
    "effects_coding_defaults",
    "fit_effects",
    "fit_effects_design",
    "fit_study_effects",
    "load_effects_inputs",
    "predict_effects",
    "prepare_effects",
    "prepare_revision_effects",
    "read_effects_suggestions",
]


def __getattr__(name: str) -> object:
    """Load database-backed exports lazily so calibration can run without a database."""
    module = _DATABASE_EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f".{module}", __name__), name)
