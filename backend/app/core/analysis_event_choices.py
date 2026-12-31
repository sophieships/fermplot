"""Analysis choices for run events and comparisons."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.core.analysis_choice_types import (
    ChoiceEffect,
    ChoiceEntry,
    ChoiceLevel,
    DefaultRule,
    FactName,
)
from app.core.run_event_limits import EVENT_KIND_RULE, EVENT_KIND_RULE_VERSION

EventChoiceKey = Literal[
    "compare_alignment",
    "compare_at_time",
    "compare_at_time_assay_tolerance",
    "compare_at_time_reading_tolerance",
    "compare_compatibility",
    "compare_event_occurrence_label",
    "compare_requested_unit",
    "event_kind",
    "event_trigger",
    "event_type",
    "event_value_matching",
    "event_value_tolerance",
    "growth_anchor_inoculation",
    "operation_mode",
    "run_time_origin",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_RESPONSE: frozenset[ChoiceLevel] = frozenset({"response"})
_RUN: frozenset[ChoiceLevel] = frozenset({"run"})
_RESULTS: frozenset[ChoiceEffect] = frozenset({"response_results"})
_COMPARE: frozenset[ChoiceEffect] = frozenset({"summary", "display"})
_SPEC = "ScientificSpecV1"
_VIEW: frozenset[ChoiceLevel] = frozenset({"view"})
_SERIES: frozenset[ChoiceEffect] = frozenset({"board_figure", "display"})
_AT_TIME_FACTS: tuple[FactName, ...] = (
    "comparison_series",
    "reading_source_kind",
    "requested_comparison_time",
    "observation_times",
)
_LEGACY = "RunComparisonRequest"
_SAVED = "TreatmentComparisonRequest"
_TYPED = "SeriesQuery"


@dataclass(frozen=True)
class SourceTolerance:
    """Default event match hours for one observation source and its per-metric exceptions."""

    default_hours: float
    metric_hours: Mapping[str, float]


EVENT_VALUE_TOLERANCES: Mapping[str, SourceTolerance] = {
    "assay_results": SourceTolerance(4.0, {}),
    "measurements": SourceTolerance(1.0, {"do": 1 / 6, "ph": 1 / 6, "temperature": 1 / 6}),
}


def event_value_tolerance_by_source(source_kind: str, metric_code: str) -> float:
    """Return hours for an event match on the selected observation source."""
    tolerance = EVENT_VALUE_TOLERANCES[source_kind]
    return tolerance.metric_hours.get(metric_code, tolerance.default_hours)


EVENT_CHOICES: Mapping[EventChoiceKey, ChoiceEntry] = {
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
        "event_value_tolerance_by_source",
        1,
        "Use 4 hours for assays, 10 minutes for DO, pH and temperature readings, "
        "and 1 hour for other online readings.",
        "tests/test_harvest_titer.py::test_harvest_tolerance_choices",
        facts=("event_selection", "reading_source_kind", "metric_code"),
        schema_paths=(
            f"{_SPEC}.calculation[event_value:v1].parameters.tolerance_hours",
            f"{_SPEC}.calculation[event_value:v1].parameters.tolerance_rule",
        ),
    ),
    "operation_mode": ChoiceEntry(
        "declaration",
        "Operation mode",
        _RUN,
        frozenset({"response_results", "display"}),
        schema_paths=("RunOperationModeUpdate.operation_mode",),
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
            f"{_SAVED}.alignment",
            f"{_SAVED}.event_anchor_kind",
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
        schema_paths=(f"{_LEGACY}.occurrence", f"{_SAVED}.occurrence", f"{_TYPED}.occurrence"),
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
        schema_paths=(
            f"{_LEGACY}.at_times.metric_code",
            f"{_LEGACY}.at_times.requested_hours",
            f"{_SAVED}.at_times.metric_code",
            f"{_SAVED}.at_times.requested_hours",
        ),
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
    "compare_compatibility": ChoiceEntry.default(
        "Compare compatibility handling",
        _VIEW,
        _COMPARE,
        "compare_warn_on_incompatibility",
        1,
        "Compare warns by default. Strict mode refuses a comparison with a compatibility warning.",
        "tests/test_retained_measurements.py::test_mixed_unit_populations_are_reduced_and_returned_separately",
        schema_paths=(f"{_LEGACY}.compatibility_mode", f"{_SAVED}.compatibility_mode"),
    ),
    "compare_requested_unit": ChoiceEntry(
        "declaration",
        "Compare unit to check for",
        _VIEW,
        _COMPARE,
        schema_paths=(f"{_LEGACY}.requested_unit", f"{_SAVED}.requested_unit"),
    ),
}
