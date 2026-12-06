"""Analysis choices for comparisons, series reads, and summary views."""

from collections.abc import Mapping

from app.core.analysis_choice_types import (
    ChoiceEffect,
    ChoiceEntry,
    ChoiceKey,
    ChoiceLevel,
    FactName,
)

_VIEW: frozenset[ChoiceLevel] = frozenset({"view"})
_FIXED: frozenset[ChoiceLevel] = frozenset()
_COMPARE: frozenset[ChoiceEffect] = frozenset({"summary", "display"})
_SERIES: frozenset[ChoiceEffect] = frozenset({"board_figure", "display"})
_BOARD: frozenset[ChoiceEffect] = frozenset({"board_figure"})
_AT_TIME_FACTS: tuple[FactName, ...] = (
    "comparison_series",
    "reading_source_kind",
    "requested_comparison_time",
    "observation_times",
)

_LEGACY = "RunComparisonRequest"
_TYPED = "SeriesQuery"
_KPI = "KpiSpec"

VIEW_CHOICES: Mapping[ChoiceKey, ChoiceEntry] = {
    "compare_alignment": ChoiceEntry.default(
        "Compare time alignment",
        _VIEW,
        frozenset({"summary", "board_figure", "display"}),
        "compare_elapsed_or_event",
        1,
        "Compare uses elapsed time when no event anchor applies.",
        "tests/test_run_comparison_frames.py::test_the_anchor_is_the_earliest_timed_event_of_any_case",
        facts=("anchor_event_type", "event_times"),
        schema_paths=(
            f"{_LEGACY}.alignment",
            f"{_LEGACY}.event_anchor_kind",
            f"{_TYPED}.alignment",
            f"{_TYPED}.event_anchor",
            f"{_TYPED}.event_anchor_kind",
        ),
    ),
    "compare_event_occurrence_label": ChoiceEntry.default(
        "Compare event occurrence",
        _VIEW,
        _COMPARE | _SERIES,
        "compare_event_occurrence_label",
        1,
        "Event alignment uses the first occurrence by default and names it when the kind repeats.",
        "tests/test_run_comparison_frames.py::test_repeated_feed_selects_and_names_occurrences",
        facts=("event_times",),
        schema_paths=(f"{_LEGACY}.occurrence", f"{_TYPED}.occurrence"),
    ),
    "growth_anchor_inoculation": ChoiceEntry.default(
        "Growth comparison anchor",
        _VIEW,
        _COMPARE | _SERIES,
        "growth_anchor_inoculation",
        1,
        "Growth comparisons align on inoculation to preserve any growth lag.",
        "tests/test_run_comparison_frames.py::test_growth_defaults_to_inoculation",
        facts=("metric_kinds",),
    ),
    "compare_at_time": ChoiceEntry(
        "declaration",
        "Compare time column metric and hour",
        _VIEW,
        _COMPARE,
        schema_paths=(f"{_LEGACY}.at_times.metric_code", f"{_LEGACY}.at_times.requested_hours"),
    ),
    "compare_at_time_assay_tolerance": ChoiceEntry.default(
        "Compare nearest assay tolerance",
        _FIXED,
        _COMPARE,
        "compare_at_time_assay_tolerance",
        1,
        "Compare uses the unique nearest eligible assay within 4 hours of the requested hour.",
        "tests/test_assay_censoring.py::test_at_time_uses_sample_hours_and_assay_tolerance_without_a_metric_category",
        facts=_AT_TIME_FACTS,
    ),
    "compare_at_time_reading_tolerance": ChoiceEntry.default(
        "Compare nearest reading tolerance",
        _FIXED,
        _COMPARE,
        "compare_at_time_reading_tolerance",
        1,
        "Compare uses the unique nearest eligible reading within 1 hour of the requested hour.",
        "tests/test_run_comparison_at_time.py::test_at_time_uses_full_resolution_and_inclusive_reading_tolerance",
        facts=_AT_TIME_FACTS,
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
    "compare_compatibility": ChoiceEntry.default(
        "Compare compatibility handling",
        _VIEW,
        _COMPARE,
        "compare_warn_on_incompatibility",
        1,
        "Compare warns by default. Strict mode refuses a comparison with a compatibility warning.",
        "tests/test_runs_api.py::TestRunEndpointsWithMocks::test_compare_runs_warns_for_unit_mismatch_and_skipped_rows",
        schema_paths=(f"{_LEGACY}.compatibility_mode",),
    ),
    "compare_requested_unit": ChoiceEntry(
        "declaration",
        "Compare unit to check for",
        _VIEW,
        _COMPARE,
        schema_paths=(f"{_LEGACY}.requested_unit",),
    ),
    "kpi_cohort": ChoiceEntry(
        "declaration",
        "KPI experiment and runs",
        _VIEW,
        _BOARD,
        schema_paths=(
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
