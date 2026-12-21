"""Analysis choices for series, summaries, and board views."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEffect, ChoiceEntry, ChoiceLevel

ViewChoiceKey = Literal[
    "design_proposal_inputs",
    "design_proposal_search",
    "effects_artifact_experiment",
    "effects_artifact_response",
    "growth_rate_window",
    "kpi_aggregation",
    "kpi_block",
    "kpi_cohort",
    "kpi_response",
    "kpi_sample_role",
    "run_summary_statistic",
    "series_acquisition",
    "series_metric_selection",
    "series_overlays",
    "series_phase_filter",
    "series_point_budget",
    "series_qualities",
    "series_run_selection",
    "series_time_range",
    "view_preserves_stored_numbers",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_COMPARE: frozenset[ChoiceEffect] = frozenset({"summary", "display"})
_VIEW: frozenset[ChoiceLevel] = frozenset({"view"})
_SERIES: frozenset[ChoiceEffect] = frozenset({"board_figure", "display"})
_BOARD: frozenset[ChoiceEffect] = frozenset({"board_figure"})
_LEGACY = "RunComparisonRequest"
_TYPED = "SeriesQuery"
_KPI = "KpiSpec"

VIEW_CHOICES: Mapping[ViewChoiceKey, ChoiceEntry] = {
    "design_proposal_inputs": ChoiceEntry(
        "declaration",
        "Design, response, block, target coefficient, noise and run order",
        _VIEW,
        _COMPARE,
        schema_paths=(
            "PlannerRequest.factors.factor_id",
            "PlannerRequest.factors.low",
            "PlannerRequest.factors.high",
            "PlannerRequest.factors.step",
            "PlannerRequest.model",
            "PlannerRequest.interaction_factor_ids",
            "PlannerRequest.term",
            "PlannerRequest.noise",
            "PlannerRequest.effect",
            "PlannerRequest.count",
            "PlannerRequest.capacity",
            "PlannerRequest.reserve",
            "PlannerRequest.centers",
            "PlannerRequest.seed",
            "PlannerRequest.placement",
            "PlannerRequest.response_id",
            "PlannerRequest.block_label",
        ),
    ),
    "design_proposal_search": ChoiceEntry.default(
        "Initial and follow-up design comparison",
        _FIXED,
        _COMPARE,
        "quantitative_design_search",
        4,
        "Compare standard designs with targeted, D and I searches. The targeted score gives "
        "85% weight to the selected variance and 15% to total factor variance on the log scale.",
        "tests/test_design_planner_preview.py::test_quadratic_alternatives_improve_precision",
        facts=("design_levels", "factor_kinds"),
    ),
    "effects_artifact_experiment": ChoiceEntry(
        "declaration",
        "Effects experiment",
        _VIEW,
        _BOARD,
        schema_paths=("EffectsSpec.experiment_id",),
    ),
    "effects_artifact_response": ChoiceEntry(
        "declaration",
        "Effects response",
        _VIEW,
        _BOARD,
        schema_paths=("EffectsSpec.response_id",),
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
    "kpi_aggregation": ChoiceEntry(
        "declaration", "KPI statistic", _VIEW, _BOARD, schema_paths=(f"{_KPI}.statistic",)
    ),
    "kpi_block": ChoiceEntry.default(
        "KPI block",
        _VIEW,
        frozenset({"board_figure"}),
        "kpi_pool_without_block",
        1,
        "Without a block, the KPI gives equal weight to every eligible run.",
        "tests/test_artifact_template_blocks_api.py::test_an_unset_kpi_captures_the_whole_cohort",
        facts=("block_selection", "run_cohort_membership"),
        schema_paths=(f"{_KPI}.block_label",),
    ),
    "kpi_cohort": ChoiceEntry(
        "declaration",
        "KPI experiment and runs",
        _VIEW,
        _BOARD,
        schema_paths=(
            f"{_KPI}.by_treatment",
            f"{_KPI}.query.experiment_id",
            f"{_KPI}.query.run_ids",
            f"{_KPI}.query.reference_run_ids",
        ),
    ),
    "kpi_response": ChoiceEntry(
        "declaration",
        "KPI response",
        _VIEW,
        _BOARD,
        schema_paths=(f"{_KPI}.response_id", f"{_KPI}.query.response_ids"),
    ),
    "kpi_sample_role": ChoiceEntry.default(
        "KPI sample role",
        _VIEW,
        _BOARD,
        "kpi_pool_without_sample_role",
        1,
        "Without a sample role, the KPI pools eligible treatment and control runs.",
        "tests/test_artifacts_api.py::test_a_role_scoped_kpi_reports_the_denominators_of_the_scope_it_pins",
        facts=("run_cohort_membership", "sample_role_selection"),
        schema_paths=(f"{_KPI}.sample_role",),
    ),
    "run_summary_statistic": ChoiceEntry(
        "declaration",
        "Run-list summary metric and statistic",
        _VIEW,
        _COMPARE,
        schema_paths=("RunSummaryColumnSelection.code", "RunSummaryColumnSelection.aggregation"),
    ),
    "series_acquisition": ChoiceEntry(
        "declaration",
        "Series acquisitions",
        _VIEW,
        _SERIES,
        schema_paths=(f"{_TYPED}.acquisition_ids",),
    ),
    "series_metric_selection": ChoiceEntry(
        "declaration",
        "Series metrics",
        _VIEW,
        _SERIES,
        schema_paths=(f"{_TYPED}.metric_ids", f"{_LEGACY}.metrics"),
    ),
    "series_overlays": ChoiceEntry(
        "declaration",
        "Series event and phase overlays",
        _VIEW,
        _SERIES,
        schema_paths=(f"{_TYPED}.include_events", f"{_TYPED}.include_phases"),
    ),
    "series_phase_filter": ChoiceEntry(
        "declaration",
        "Series phase filter",
        _VIEW,
        frozenset({"summary", "board_figure", "display"}),
        schema_paths=(f"{_TYPED}.phase_filter", f"{_LEGACY}.phase_filter"),
    ),
    "series_point_budget": ChoiceEntry.default(
        "Series point budget",
        _VIEW,
        _SERIES,
        "series_min_max_point_budget",
        1,
        "Views use min-max reduction for series over the budget, which defaults to 1,000 points.",
        "tests/test_scientific_queries.py::test_series_query_and_legacy_comparison_agree_on_one_fixture",
        schema_paths=(f"{_TYPED}.point_budget", f"{_LEGACY}.max_points_per_series"),
    ),
    "series_qualities": ChoiceEntry.default(
        "Compare and series input qualities",
        _VIEW,
        frozenset({"summary", "board_figure", "display"}),
        "series_good_and_suspect",
        1,
        "Compare and series views include good and suspect readings by default. "
        "Responses default to good readings only.",
        "tests/test_scientific_queries.py::test_series_query_and_legacy_comparison_agree_on_one_fixture",
        schema_paths=(f"{_LEGACY}.quality", f"{_TYPED}.quality"),
    ),
    "series_run_selection": ChoiceEntry(
        "declaration",
        "Series runs",
        _VIEW,
        frozenset({"summary", "board_figure", "display"}),
        schema_paths=(f"{_TYPED}.run_ids", f"{_LEGACY}.run_ids"),
    ),
    "series_time_range": ChoiceEntry(
        "declaration",
        "Series time range",
        _VIEW,
        _SERIES,
        schema_paths=(f"{_TYPED}.start_hours", f"{_TYPED}.end_hours"),
    ),
}
