"""Register the choices that affect fermPlot's analysis and claims."""

from collections.abc import Mapping

from app.core.analysis_choice_types import (
    ChoiceEffect,
    ChoiceEntry,
    ChoiceKey,
    ChoiceLevel,
    DefaultRule,
    FactClass,
    FactName,
)
from app.core.analysis_view_choices import VIEW_CHOICES
from app.core.run_event_limits import EVENT_KIND_RULE, EVENT_KIND_RULE_VERSION
from app.core.withdrawal_kinds import (
    SAMPLE_SHARE_WARNING,
    SAMPLE_SHARE_WARNING_RULE,
    SAMPLE_SHARE_WARNING_VERSION,
    WITHDRAWAL_KIND_RULE,
    WITHDRAWAL_KIND_VERSION,
)

FACTS: Mapping[FactName, FactClass] = {
    "acquisition_eligibility": "recorded",
    "anchor_event_type": "declared",
    "block_selection": "declared",
    "comparison_series": "recorded",
    "declared_run_origin": "declared",
    "design_blocks_and_factors": "declared",
    "design_levels": "declared",
    "import_timezone_setting": "declared",
    "event_selection": "declared",
    "event_source_label": "declared",
    "event_times": "recorded",
    "growth_readings": "observed",
    "effect_residuals": "observed",
    "observation_times": "recorded",
    "quality_rule_configuration": "declared",
    "reading_source_kind": "recorded",
    "replicate_membership": "declared",
    "requested_comparison_time": "declared",
    "response_scale": "declared",
    "run_cohort_membership": "recorded",
    "run_origin_base": "recorded",
    "sample_role_selection": "declared",
}


_EFFECTS_MODEL_TEST = (
    "tests/test_study_effects.py"
    "::test_balanced_blocked_factorial_matches_the_textbook_two_way_analysis"
)
_MINIMAL_SPEC_TEST = (
    "tests/test_scientific_specs.py::test_minimal_spec_dumps_every_effective_default"
)
_RESPONSE_DEFAULTS_TEST = (
    "tests/test_response_definition_refusals.py"
    "::test_new_responses_default_to_descriptive_raw_and_non_primary"
)

_FIXED: frozenset[ChoiceLevel] = frozenset()
_ORGANIZATION: frozenset[ChoiceLevel] = frozenset({"organisation"})
_RESPONSE: frozenset[ChoiceLevel] = frozenset({"response"})
_RUN: frozenset[ChoiceLevel] = frozenset({"run"})
_RESULTS: frozenset[ChoiceEffect] = frozenset({"response_results"})
_EFFECTS: frozenset[ChoiceEffect] = frozenset({"effects_read"})
_COMPARE: frozenset[ChoiceEffect] = frozenset({"summary", "display"})


_SPEC = "ScientificSpecV1"
_AUTHORING = "ResponseBatch.responses[ResponseUpsert]"

ANALYSIS_CHOICES: Mapping[ChoiceKey, ChoiceEntry] = {
    **VIEW_CHOICES,
    "withdrawal_kind": ChoiceEntry(
        "declaration",
        "Withdrawal kind",
        _RUN,
        frozenset({"response_results", "display"}),
        rule=DefaultRule(
            WITHDRAWAL_KIND_RULE,
            WITHDRAWAL_KIND_VERSION,
            "An unstated withdrawal kind is an analytical sample.",
            (),
            "tests/test_withdrawal_kinds.py::test_withdrawal_kinds_and_correction",
        ),
    ),
    "sample_share_warning": ChoiceEntry.default(
        "Analytical sample share warning",
        _FIXED,
        frozenset({"display"}),
        SAMPLE_SHARE_WARNING_RULE,
        SAMPLE_SHARE_WARNING_VERSION,
        f"Warn when one analytical sample exceeds {SAMPLE_SHARE_WARNING:.0%} of working volume.",
        "tests/test_withdrawal_kinds.py::test_balance_withdrawals_and_sample_share",
    ),
    "analysis_scale": ChoiceEntry.default(
        "Effects analysis scale",
        _RESPONSE,
        _EFFECTS,
        "raw_analysis_scale",
        1,
        "Effects uses the raw scale unless you choose a log scale.",
        _RESPONSE_DEFAULTS_TEST,
        schema_paths=(f"{_AUTHORING}.analysis_scale",),
    ),
    "default_timezone": ChoiceEntry.default(
        "Default import time zone",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "board_figure", "display"}),
        "import_timezone_utc",
        1,
        "The upload form starts in UTC when the organization has no import time zone setting.",
        "tests/test_settings_api.py::test_missing_default_timezone_uses_utc",
        facts=("import_timezone_setting",),
    ),
    "effects_comparison_family": ChoiceEntry.default(
        "Effects comparison family",
        _FIXED,
        _EFFECTS,
        "effects_each_effect_alone",
        1,
        "Effects judges each contrast alone at the test level.",
        _EFFECTS_MODEL_TEST,
        schema_paths=("EffectsFit.comparison_family",),
    ),
    "effects_model_terms": ChoiceEntry.default(
        "Effects model terms",
        _FIXED,
        _EFFECTS,
        "effects_terms_from_design",
        2,
        "Before reading responses, Effects includes two-factor interactions when the design's"
        " units support full rank and at least one residual degree of freedom.",
        "tests/test_study_effects_screening.py::test_responses_with_different_missing_values_use_the_same_model",
        facts=("design_blocks_and_factors",),
        schema_paths=("EffectsFit.screening",),
    ),
    "effects_outlier_test": ChoiceEntry.default(
        "Effects outlier test",
        _FIXED,
        _EFFECTS,
        "effects_bonferroni_studentized_outlier",
        1,
        "Flag the run with the largest externally studentized residual when its"
        " Bonferroni-adjusted p-value across the fitted runs is below the test level.",
        (
            "tests/test_study_effects_oracle.py"
            "::test_a_planted_outlier_matches_the_reference_and_stays_in_the_fit"
        ),
        facts=("effect_residuals",),
    ),
    "effects_reference_level": ChoiceEntry.default(
        "Effects reference level",
        _FIXED,
        _EFFECTS,
        "effects_first_level",
        1,
        "Use the first level in numeric order if all are finite numbers, otherwise in text order.",
        _EFFECTS_MODEL_TEST,
        facts=("design_levels",),
    ),
    "effects_replicate_mean": ChoiceEntry.default(
        "Effects replicate aggregation",
        _FIXED,
        _EFFECTS,
        "effects_mean_on_analysis_scale",
        1,
        "Effects averages a replicate group's available values on the declared analysis scale.",
        "tests/test_study_effects.py::test_a_units_values_are_averaged_on_the_analysis_scale",
        facts=("replicate_membership", "response_scale"),
    ),
    "cohort_exclusion": ChoiceEntry.default(
        "Study summary and KPI cohort eligibility",
        _FIXED,
        frozenset({"summary", "board_figure", "effects_read"}),
        "summary_cohort_eligibility",
        1,
        "Summaries and KPIs exclude reference, archived, unplanned, blank, and unclassified runs.",
        "tests/test_response_foundation.py::test_summary_exclusion_accounting_is_disjoint_and_keeps_empty_blocks_visible",
        facts=("run_cohort_membership",),
    ),
    "effects_run_eligibility": ChoiceEntry.default(
        "Effects run eligibility",
        _FIXED,
        _EFFECTS,
        "effects_fit_cohort",
        1,
        "Exclude reference, archived, unplanned, blank, unclassified, and validation runs.",
        "tests/test_study_effects_units.py::test_runs_that_are_not_units_are_counted_by_reason_and_never_reach_the_fit",
        facts=("run_cohort_membership", "design_levels"),
    ),
    "effects_test_level_and_power": ChoiceEntry.default(
        "Effects test level and power",
        _ORGANIZATION,
        _EFFECTS,
        "effects_test_level_and_power",
        1,
        "The initial convention uses a 5% test level for the resolution threshold and"
        " 80% power at that level for the detectable effect.",
        _EFFECTS_MODEL_TEST,
        schema_paths=(
            "AnalysisConventionsV1.confidence_level",
            "AnalysisConventionsV1.power",
            "EffectsFit.test_level",
            "EffectsFit.power",
            "EffectsFit.effects.resolution_threshold",
            "EffectsFit.effects.detectable_effect",
        ),
    ),
    "effects_unresolved_is_not_no_difference": ChoiceEntry(
        "guarantee",
        "An unresolved effect is reported as unresolved",
        _FIXED,
        frozenset({"display", "board_figure"}),
        enforced_by=(
            (
                "frontend/src/features/experiments/__tests__/study-results-effects.test.tsx"
                "::describes an unresolved effect without claiming equivalence"
            ),
            (
                "tests/test_author_demo_boards.py"
                "::test_the_lead_report_states_an_unresolved_difference_and_cites_its_evidence"
            ),
        ),
    ),
    "event_kind": ChoiceEntry(
        "declaration",
        "Event kind",
        _RUN,
        frozenset({"response_results", "display"}),
        rule=DefaultRule(
            EVENT_KIND_RULE,
            EVENT_KIND_RULE_VERSION,
            "Match the source label to a catalog alias. With no match, use Unassigned.",
            ("event_source_label",),
            "tests/test_event_kinds_api.py::test_recorded_labels_are_preserved_and_classified",
        ),
        schema_paths=("RunEventUpdate.event_kind",),
    ),
    "event_trigger": ChoiceEntry(
        "declaration",
        "Event trigger",
        _RUN,
        frozenset({"display"}),
        schema_paths=(
            "RunEventUpdate.trigger[time].kind",
            "RunEventUpdate.trigger[criterion].kind",
            "RunEventUpdate.trigger[criterion].metric",
            "RunEventUpdate.trigger[criterion].operator",
            "RunEventUpdate.trigger[criterion].value",
        ),
    ),
    "event_type": ChoiceEntry(
        "declaration",
        "Event source label",
        _RUN,
        frozenset({"response_results", "summary", "board_figure", "display"}),
        schema_paths=("RunEventCreate.event_type",),
    ),
    "event_value_matching": ChoiceEntry(
        "declaration",
        "Event value matching direction",
        _RESPONSE,
        _RESULTS,
        schema_paths=(f"{_SPEC}.calculation[event_value:v1].parameters.selection",),
    ),
    "event_value_tolerance": ChoiceEntry.default(
        "Event value tolerance",
        _RESPONSE,
        _RESULTS,
        "exact_event_zero_tolerance",
        1,
        "Exact event matching uses zero tolerance. Other directions require a positive tolerance.",
        "tests/test_scientific_specs.py::test_exact_event_selection_persists_its_zero_tolerance",
        facts=("event_selection",),
        schema_paths=(f"{_SPEC}.calculation[event_value:v1].parameters.tolerance_hours",),
    ),
    "filter_coverage": ChoiceEntry(
        "guarantee",
        "Response filters account for unavailable comparisons",
        _FIXED,
        frozenset({"effects_read", "summary", "board_figure", "display"}),
        enforced_by=(
            "tests/test_prepared_matrix_filter.py::test_table_filter_reports_every_stale_candidate_before_paging",
            "tests/test_prepared_matrix_filter.py::test_table_response_filter_retains_missing_input_and_unavailable_evidence",
        ),
    ),
    "growth_rate_window": ChoiceEntry.default(
        "Exploratory growth-rate window",
        _FIXED,
        frozenset({"display"}),
        "steepest_qualifying_doubling_window",
        1,
        "Use the steepest eligible log-linear doubling window with R² at least 0.95.",
        "tests/test_growth_window.py::test_the_search_agrees_with_the_contract_rule_on_noisy_logistic_curves",
        facts=("growth_readings", "observation_times"),
    ),
    "one_definition_per_response": ChoiceEntry(
        "guarantee",
        "One definition per response, with a reason for each missing input",
        _FIXED,
        frozenset({"response_results", "effects_read", "summary", "board_figure"}),
        enforced_by=(
            "tests/test_response_jobs_publication.py::test_one_response_version_reports_the_missing_phase_without_fallback",
        ),
        schema_paths=(f"{_SPEC}.selection.missing_policy",),
    ),
    "operation_mode": ChoiceEntry(
        "declaration",
        "Operation mode",
        _RUN,
        frozenset({"response_results", "display"}),
        schema_paths=("RunOperationModeUpdate.operation_mode",),
    ),
    "primary_response": ChoiceEntry.default(
        "Primary response designation",
        _RESPONSE,
        _COMPARE,
        "response_non_primary",
        1,
        "A response becomes primary when you designate it.",
        _RESPONSE_DEFAULTS_TEST,
        schema_paths=(f"{_AUTHORING}.is_primary",),
    ),
    "quality_flag_severity": ChoiceEntry.default(
        "Automatic quality flag severity",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "display"}),
        "quality_flag_warn",
        1,
        "Severity defaults to warning. Warnings and errors mark readings suspect.",
        "tests/test_quality_rules.py::test_range_rule_flags_below_range_values",
        facts=("quality_rule_configuration",),
    ),
    "rate_fit": ChoiceEntry.default(
        "Response rate fit",
        _RESPONSE,
        _RESULTS,
        "response_rate_linear_fit",
        1,
        "A response rate uses a linear fit unless you choose a log-linear fit.",
        "tests/test_scientific_methods.py::test_registry_parameters_fixtures_and_identity_are_usable[rate:v1]",
        schema_paths=(f"{_SPEC}.calculation[rate:v1].parameters.fit",),
    ),
    "rate_input_basis": ChoiceEntry(
        "declaration",
        "Response rate input basis",
        _RESPONSE,
        _RESULTS,
        schema_paths=(
            f"{_SPEC}.calculation[rate:v1].parameters.input_basis.unit_id",
            f"{_SPEC}.calculation[rate:v1].parameters.input_basis.dimensionless",
        ),
    ),
    "raw_reading_immutable": ChoiceEntry(
        "guarantee",
        "Raw readings stay unchanged",
        _FIXED,
        frozenset({"response_results", "display"}),
        enforced_by=(
            "tests/test_curation_reprocess.py::test_reprocess_replays_then_reverses_current_rows",
        ),
    ),
    "reading_quality_rules": ChoiceEntry.default(
        "Reading quality rules",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "display"}),
        "quality_default_range_rule",
        1,
        "A metric without configured quality rules uses the range check.",
        "tests/test_quality_rules.py::test_range_rule_flags_below_range_values",
        facts=("quality_rule_configuration",),
    ),
    "response_acquisition": ChoiceEntry.default(
        "Response acquisition selection",
        _RESPONSE,
        _RESULTS,
        "response_single_eligible_acquisition",
        1,
        "A run supplies its only eligible acquisition unless you bind acquisitions explicitly.",
        _MINIMAL_SPEC_TEST,
        facts=("acquisition_eligibility",),
        schema_paths=(
            f"{_SPEC}.input.acquisition_selection[unique_eligible_acquisition:v1].policy",
            f"{_SPEC}.input.acquisition_selection[explicit_per_run:v1].policy",
            f"{_SPEC}.input.acquisition_selection[explicit_per_run:v1].bindings.acquisition_id",
        ),
    ),
    "response_input": ChoiceEntry(
        "declaration",
        "Response metric and observation source",
        _RESPONSE,
        _RESULTS,
        schema_paths=(
            f"{_SPEC}.input.metric_id",
            f"{_SPEC}.input.source_kind",
            f"{_SPEC}.input.assay_method",
        ),
    ),
    "response_method": ChoiceEntry(
        "declaration",
        "Response calculation method",
        _RESPONSE,
        _RESULTS,
        schema_paths=(
            f"{_SPEC}.calculation[event_value:v1].method",
            f"{_SPEC}.calculation[last:v1].method",
            f"{_SPEC}.calculation[max:v1].method",
            f"{_SPEC}.calculation[min:v1].method",
            f"{_SPEC}.calculation[rate:v1].method",
            f"{_SPEC}.calculation[sample_mean:v1].method",
        ),
    ),
    "response_objective": ChoiceEntry.default(
        "Response objective and target",
        _RESPONSE,
        frozenset({"summary", "board_figure", "display"}),
        "response_descriptive_objective",
        1,
        "A response defaults to descriptive. You can choose a ranking or range objective.",
        _RESPONSE_DEFAULTS_TEST,
        schema_paths=(
            f"{_AUTHORING}.objective",
            f"{_AUTHORING}.target_value",
            f"{_AUTHORING}.range_low",
            f"{_AUTHORING}.range_high",
        ),
    ),
    "response_output_unit": ChoiceEntry(
        "declaration",
        "Response output unit or dimensionless identity",
        _RESPONSE,
        _RESULTS,
        schema_paths=(
            f"{_SPEC}.output.unit_id",
            f"{_SPEC}.output.dimensionless",
        ),
    ),
    "response_qualities": ChoiceEntry.default(
        "Response input qualities",
        _RESPONSE,
        _RESULTS,
        "response_good_only",
        1,
        "Responses use good readings by default. You can also admit suspect readings.",
        _MINIMAL_SPEC_TEST,
        schema_paths=(f"{_SPEC}.selection.quality",),
    ),
    "response_window": ChoiceEntry.default(
        "Response time window",
        _RESPONSE,
        _RESULTS,
        "response_whole_run",
        1,
        "A response uses the whole run unless you select a time window.",
        _MINIMAL_SPEC_TEST,
        schema_paths=(
            f"{_SPEC}.selection.window[all].kind",
            f"{_SPEC}.selection.window[interval].kind",
            f"{_SPEC}.selection.window[interval].start_hours",
            f"{_SPEC}.selection.window[interval].end_hours",
            f"{_SPEC}.selection.window[phase].kind",
            f"{_SPEC}.selection.window[phase].phase[unique_phase_type:v1].policy",
            f"{_SPEC}.selection.window[phase].phase[unique_phase_type:v1].phase_type",
            f"{_SPEC}.selection.window[phase].phase[explicit_per_run:v1].policy",
            f"{_SPEC}.selection.window[phase].phase[explicit_per_run:v1].bindings.phase_id",
            f"{_SPEC}.selection.window[event].kind",
            f"{_SPEC}.selection.window[event].event[unique_event_type:v1].policy",
            f"{_SPEC}.selection.window[event].event[unique_event_type:v1].event_type",
            f"{_SPEC}.selection.window[event].event[unique_event_kind:v1].policy",
            f"{_SPEC}.selection.window[event].event[unique_event_kind:v1].event_kind",
            f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].policy",
            f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].bindings.event_id",
            f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].bindings.event_kind",
        ),
    ),
    "result_method_and_version": ChoiceEntry(
        "guarantee",
        "Each retained response result names its method and version",
        _FIXED,
        _RESULTS,
        enforced_by=(
            "tests/test_retained_execution.py::test_rate_replay_uses_retained_basis_values_and_preserves_legacy_unit_shape",
            "tests/test_retained_input_graph.py::test_complete_graph_pins_source_and_scalar_history",
        ),
    ),
    "run_design": ChoiceEntry(
        "declaration",
        "Design unit role, block, factor levels, and replicate kind",
        frozenset({"experiment"}),
        frozenset({"effects_read", "summary", "board_figure"}),
    ),
    "run_time_origin": ChoiceEntry.default(
        "Run time origin",
        _RUN,
        frozenset({"response_results", "summary", "board_figure", "display"}),
        "earliest_recorded_instant",
        1,
        "A declared origin wins. Otherwise use the earliest recorded instant "
        "or an earlier undeclared base.",
        "tests/test_elapsed.py::test_an_inferred_origin_stays_when_every_instant_is_later",
        facts=("declared_run_origin", "run_origin_base", "observation_times"),
    ),
    "technical_replicates_in_response": ChoiceEntry(
        "guarantee",
        "Last and event-value ties report ambiguity",
        _FIXED,
        _RESULTS,
        enforced_by=(
            "tests/test_scientific_methods.py::test_last_with_two_observations_at_the_winning_time_is_ambiguous_even_when_equal",
            "tests/test_scientific_methods.py::test_two_observations_at_the_exact_instant_are_ambiguous_even_when_equal",
        ),
    ),
    "view_preserves_stored_numbers": ChoiceEntry(
        "guarantee",
        "Views preserve stored numbers",
        _FIXED,
        frozenset({"summary", "board_figure", "display"}),
        enforced_by=(
            "tests/test_retained_execution.py::test_prepared_context_changes_preserve_scalar_and_update_summary_eligibility",
            "tests/test_retained_execution.py::test_retained_matrix_exports_match_live_and_completion_representations",
        ),
    ),
}
