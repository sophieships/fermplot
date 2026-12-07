"""Types shared by the analysis choice register and its API."""

from dataclasses import dataclass
from typing import Literal

ChoiceKind = Literal["guarantee", "default", "declaration"]
ChoiceLevel = Literal["organisation", "experiment", "run", "response", "view"]
ChoiceEffect = Literal["response_results", "effects_read", "summary", "board_figure", "display"]
FactName = Literal[
    "acquisition_eligibility",
    "anchor_event_type",
    "block_selection",
    "comparison_series",
    "control_levels",
    "declared_run_origin",
    "design_blocks_and_factors",
    "design_levels",
    "effect_residuals",
    "factor_kinds",
    "import_timezone_setting",
    "metric_code",
    "metric_kinds",
    "event_selection",
    "event_source_label",
    "event_times",
    "growth_readings",
    "observation_times",
    "ph_calibration_buffers",
    "ph_readings",
    "quality_rule_configuration",
    "reading_source_kind",
    "replicate_membership",
    "requested_comparison_time",
    "primary_response_objective",
    "response_scale",
    "run_cohort_membership",
    "run_origin_base",
    "sample_role_selection",
]
FactClass = Literal["declared", "recorded", "observed"]


@dataclass(frozen=True, slots=True)
class DefaultRule:
    """The versioned reason and evidence for a default."""

    id: str
    version: int
    reason: str
    facts: tuple[FactName, ...]
    test: str


@dataclass(frozen=True, slots=True)
class ChoiceEntry:
    """Where a choice applies and how the register accounts for it."""

    kind: ChoiceKind
    label: str
    settable_at: frozenset[ChoiceLevel]
    affects: frozenset[ChoiceEffect]
    rule: DefaultRule | None = None
    enforced_by: tuple[str, ...] = ()
    schema_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Require evidence that matches the choice kind."""
        if self.kind == "default" and self.rule is None:
            raise ValueError("A default requires a rule")
        if self.kind == "guarantee" and self.rule is not None:
            raise ValueError("A guarantee cannot have a default rule")
        if (self.kind == "guarantee") != bool(self.enforced_by):
            raise ValueError("Only guarantees require enforcing tests")

    @property
    def made_before_results(self) -> bool:
        """Derive when a choice applies from its settable levels."""
        return bool(self.settable_at) and "view" not in self.settable_at

    @classmethod
    def default(
        cls,
        label: str,
        settable_at: frozenset[ChoiceLevel],
        affects: frozenset[ChoiceEffect],
        rule_id: str,
        version: int,
        reason: str,
        test: str,
        *,
        facts: tuple[FactName, ...] = (),
        schema_paths: tuple[str, ...] = (),
    ) -> "ChoiceEntry":
        """Register a default with its rule and evidence."""
        return cls(
            "default",
            label,
            settable_at,
            affects,
            rule=DefaultRule(rule_id, version, reason, facts, test),
            schema_paths=schema_paths,
        )
