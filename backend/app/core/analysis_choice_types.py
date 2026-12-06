"""Types shared by the analysis choice register and its API."""

from dataclasses import dataclass
from typing import Literal

ChoiceKey = Literal[
    "analysis_scale",
    "cohort_exclusion",
    "compare_alignment",
    "compare_at_time",
    "compare_at_time_assay_tolerance",
    "compare_at_time_reading_tolerance",
    "compare_compatibility",
    "compare_event_occurrence_label",
    "compare_requested_unit",
    "default_timezone",
    "effects_comparison_family",
    "effects_model_terms",
    "effects_outlier_test",
    "effects_reference_level",
    "effects_replicate_mean",
    "effects_run_eligibility",
    "effects_test_level_and_power",
    "effects_unresolved_is_not_no_difference",
    "event_kind",
    "event_trigger",
    "event_type",
    "event_value_matching",
    "event_value_tolerance",
    "growth_anchor_inoculation",
    "filter_coverage",
    "growth_rate_window",
    "kpi_aggregation",
    "kpi_block",
    "kpi_cohort",
    "kpi_response",
    "kpi_sample_role",
    "one_definition_per_response",
    "operation_mode",
    "primary_response",
    "quality_flag_severity",
    "rate_fit",
    "rate_input_basis",
    "raw_reading_immutable",
    "reading_quality_rules",
    "response_acquisition",
    "response_input",
    "response_method",
    "response_objective",
    "response_output_unit",
    "response_qualities",
    "response_window",
    "result_method_and_version",
    "run_design",
    "run_summary_statistic",
    "run_time_origin",
    "series_acquisition",
    "series_metric_selection",
    "series_overlays",
    "series_phase_filter",
    "series_point_budget",
    "series_qualities",
    "series_run_selection",
    "series_time_range",
    "technical_replicates_in_response",
    "view_preserves_stored_numbers",
]

ChoiceKind = Literal["guarantee", "default", "declaration"]
ChoiceLevel = Literal["organisation", "experiment", "run", "response", "view"]
ChoiceEffect = Literal["response_results", "effects_read", "summary", "board_figure", "display"]
FactName = Literal[
    "acquisition_eligibility",
    "anchor_event_type",
    "block_selection",
    "comparison_series",
    "declared_run_origin",
    "design_blocks_and_factors",
    "design_levels",
    "effect_residuals",
    "import_timezone_setting",
    "metric_kinds",
    "event_selection",
    "event_source_label",
    "event_times",
    "growth_readings",
    "observation_times",
    "quality_rule_configuration",
    "reading_source_kind",
    "replicate_membership",
    "requested_comparison_time",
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
