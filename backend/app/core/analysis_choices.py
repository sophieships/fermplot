"""Assemble the analysis choice register and its fact vocabulary."""

from collections.abc import Iterable, Mapping

from app.core.analysis_balance_choices import BALANCE_CHOICES, BalanceChoiceKey
from app.core.analysis_choice_types import ChoiceEntry, FactClass, FactName
from app.core.analysis_convention_choices import CONVENTION_CHOICES, ConventionChoiceKey
from app.core.analysis_effects_choices import EFFECTS_CHOICES, EffectsChoiceKey
from app.core.analysis_event_choices import EVENT_CHOICES, EventChoiceKey
from app.core.analysis_fitting_choices import FITTING_CHOICES, FittingChoiceKey
from app.core.analysis_response_choices import RESPONSE_CHOICES, ResponseChoiceKey
from app.core.analysis_view_choices import VIEW_CHOICES, ViewChoiceKey

ChoiceKey = (
    EffectsChoiceKey
    | EventChoiceKey
    | ResponseChoiceKey
    | ViewChoiceKey
    | ConventionChoiceKey
    | BalanceChoiceKey
    | FittingChoiceKey
)

FACTS: Mapping[FactName, FactClass] = {
    "acquisition_eligibility": "recorded",
    "anchor_event_type": "declared",
    "block_selection": "declared",
    "comparison_series": "recorded",
    "control_levels": "declared",
    "declared_run_origin": "declared",
    "design_blocks_and_factors": "declared",
    "design_levels": "declared",
    "import_timezone_setting": "declared",
    "metric_code": "declared",
    "metric_kinds": "declared",
    "event_selection": "declared",
    "event_source_label": "declared",
    "event_times": "recorded",
    "growth_readings": "observed",
    "effect_residuals": "observed",
    "factor_kinds": "declared",
    "observation_times": "recorded",
    "ph_calibration_buffers": "declared",
    "ph_readings": "observed",
    "quality_rule_configuration": "declared",
    "reading_source_kind": "recorded",
    "replicate_membership": "declared",
    "requested_comparison_time": "declared",
    "primary_response_objective": "declared",
    "response_scale": "declared",
    "run_cohort_membership": "recorded",
    "run_origin_base": "recorded",
    "sample_role_selection": "declared",
}


def _assemble_choices(
    *domains: Iterable[tuple[ChoiceKey, ChoiceEntry]],
) -> dict[ChoiceKey, ChoiceEntry]:
    choices: dict[ChoiceKey, ChoiceEntry] = {}
    for domain in domains:
        for key, entry in domain:
            if key in choices:
                raise ValueError(f"Duplicate analysis choice: {key}")
            choices[key] = entry
    return choices


ANALYSIS_CHOICES: Mapping[ChoiceKey, ChoiceEntry] = _assemble_choices(
    EVENT_CHOICES.items(),
    VIEW_CHOICES.items(),
    EFFECTS_CHOICES.items(),
    RESPONSE_CHOICES.items(),
    CONVENTION_CHOICES.items(),
    BALANCE_CHOICES.items(),
    FITTING_CHOICES.items(),
)
