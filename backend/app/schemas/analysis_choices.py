"""Wire models for the analysis choice register."""

from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator

from app.core.analysis_choice_types import (
    ChoiceEffect,
    ChoiceKind,
    ChoiceLevel,
    FactClass,
    FactName,
)
from app.schemas.analysis_choice_records import RegisteredChoiceKey
from app.schemas.common import Closed
from app.schemas.response_templates import ResponseAuthoringRead


class DefaultRuleRead(Closed):
    """The versioned reason and fact names for a default."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    version: int
    reason: str
    facts: tuple[FactName, ...]


class _ChoiceRead(Closed):
    model_config = ConfigDict(from_attributes=True)

    label: str
    settable_at: tuple[ChoiceLevel, ...]
    made_before_results: bool
    affects: tuple[ChoiceEffect, ...]

    @field_validator("settable_at", "affects", mode="before")
    @classmethod
    def _order_sets(cls, values: Iterable[str]) -> tuple[str, ...]:
        return tuple(sorted(values))


class GuaranteeChoiceRead(_ChoiceRead):
    """A fixed rule that protects the meaning of a result."""

    kind: Literal["guarantee"]


class DefaultChoiceRead(_ChoiceRead):
    """A choice supplied by a versioned rule."""

    kind: Literal["default"]
    rule: DefaultRuleRead


class DeclarationChoiceRead(_ChoiceRead):
    """A choice that needs a fact supplied by a person or source."""

    kind: Literal["declaration"]
    rule: DefaultRuleRead | None = Field(default=None, exclude_if=lambda rule: rule is None)


AnalysisChoiceRead = Annotated[
    GuaranteeChoiceRead | DefaultChoiceRead | DeclarationChoiceRead, Field(discriminator="kind")
]


class ChoiceLabelsRead(Closed):
    """Display labels for the register vocabularies."""

    kinds: dict[ChoiceKind, str]
    levels: dict[ChoiceLevel, str]
    affects: dict[ChoiceEffect, str]
    facts: dict[FactName, str]


class AnalysisChoicesRead(Closed):
    """The choice register, its vocabulary and defaults for response authoring."""

    choices: dict[RegisteredChoiceKey, AnalysisChoiceRead]
    facts: dict[FactName, FactClass]
    labels: ChoiceLabelsRead
    response_authoring: ResponseAuthoringRead


CHOICE_LABELS = ChoiceLabelsRead(
    kinds={"guarantee": "Guarantee", "default": "Default", "declaration": "Declaration"},
    levels={
        "organisation": "Organization",
        "experiment": "Experiment",
        "run": "Run",
        "response": "Response",
        "view": "View",
    },
    affects={
        "response_results": "Response results",
        "effects_read": "Effects read",
        "summary": "Summary",
        "board_figure": "Board figure",
        "display": "Display",
    },
    facts={
        "acquisition_eligibility": "Eligible acquisitions",
        "anchor_event_type": "Selected anchor event type",
        "block_selection": "Selected block",
        "comparison_series": "Comparison series",
        "declared_run_origin": "Declared run origin",
        "design_blocks_and_factors": "Design blocks and factors",
        "design_levels": "Design levels",
        "control_levels": "Declared control levels",
        "effect_residuals": "Effects model residuals",
        "factor_kinds": "Declared factor kinds",
        "import_timezone_setting": "Import time zone setting",
        "event_selection": "Event matching direction",
        "event_source_label": "Event source label",
        "event_times": "Recorded event times",
        "growth_readings": "Growth readings",
        "metric_kinds": "Declared metric kinds",
        "ph_calibration_buffers": "Declared pH calibration buffers",
        "ph_readings": "Inline pH readings",
        "observation_times": "Observation times",
        "quality_rule_configuration": "Configured quality rules",
        "reading_source_kind": "Reading source kind",
        "metric_code": "Metric code",
        "replicate_membership": "Replicate membership",
        "requested_comparison_time": "Requested comparison time",
        "response_scale": "Response scale",
        "run_cohort_membership": "Run cohort membership",
        "run_origin_base": "Recorded run origin",
        "sample_identity": "Sample identity",
        "sample_role_selection": "Selected sample role",
    },
)
