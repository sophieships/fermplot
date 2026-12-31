"""Analysis choices for scalar responses."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEffect, ChoiceEntry, ChoiceLevel

ResponseChoiceKey = Literal[
    "filter_coverage",
    "one_definition_per_response",
    "primary_response",
    "rate_fit",
    "rate_input_basis",
    "response_acquisition",
    "response_input",
    "response_method",
    "response_objective",
    "response_output_unit",
    "response_qualities",
    "response_quantity",
    "response_window",
    "result_method_and_version",
    "technical_replicates_in_response",
]

_MINIMAL_SPEC_TEST = (
    "tests/test_scientific_specs.py::test_minimal_spec_dumps_every_effective_default"
)
_RESPONSE_DEFAULTS_TEST = (
    "tests/test_response_definition_refusals.py"
    "::test_new_responses_default_to_descriptive_raw_and_non_primary"
)
_FIXED: frozenset[ChoiceLevel] = frozenset()
_RESPONSE: frozenset[ChoiceLevel] = frozenset({"response"})
_RESULTS: frozenset[ChoiceEffect] = frozenset({"response_results"})
_COMPARE: frozenset[ChoiceEffect] = frozenset({"summary", "display"})
_SPEC = "ScientificSpecV1"
_BALANCE = "ScientificSpecV2"
_BALANCE_INPUTS = tuple(
    f"{_BALANCE}.{path}"
    for path in (
        "inputs",
        "species.inputs",
        "gas[composition].lines.flow",
        "gas[composition].lines.oxygen[SpecInput]",
        "gas[composition].lines.carbon_dioxide[SpecInput]",
        "gas[composition].lines.inert[SpecInput]",
        "gas[composition].lines.water",
        "gas[composition].outlet.oxygen",
        "gas[composition].outlet.carbon_dioxide",
        "gas[composition].outlet.flow.flow",
        "gas[composition].outlet.inert.fraction",
        "gas[composition].outlet.water",
        *(
            f"gas[rates].{role}.{field}"
            for role in ("oxygen_uptake", "carbon_dioxide_release")
            for field in ("rate", "divided_by[SpecInput]")
        ),
        *(f"gas[totals].{role}.total" for role in ("oxygen_uptake", "carbon_dioxide_release")),
    )
)
_AUTHORING = "ResponseBatch.responses[ResponseUpsert]"

RESPONSE_CHOICES: Mapping[ResponseChoiceKey, ChoiceEntry] = {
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
    "one_definition_per_response": ChoiceEntry(
        "guarantee",
        "One definition per response, with a reason for each missing input",
        _FIXED,
        frozenset({"response_results", "effects_read", "summary", "board_figure"}),
        enforced_by=(
            "tests/test_response_jobs_publication.py::test_one_response_version_reports_the_missing_phase_without_fallback",
        ),
        schema_paths=(f"{_SPEC}.selection.missing_policy", f"{_BALANCE}.selection.missing_policy"),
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
            "PilotMetricApproval.rate_approvals.input_basis.unit_id",
            "PilotMetricApproval.rate_approvals.input_basis.dimensionless",
        ),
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
            *(
                f"{path}.acquisition_selection{field}"
                for path in _BALANCE_INPUTS
                for field in (
                    "[unique_eligible_acquisition:v1].policy",
                    "[explicit_per_run:v1].policy",
                    "[explicit_per_run:v1].bindings.acquisition_id",
                )
            ),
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
            f"{_SPEC}.input.titer_basis",
            f"{_SPEC}.input.density_kg_per_l",
            *(
                f"{path}.{field}"
                for path in _BALANCE_INPUTS
                for field in ("metric_id", "source_kind", "assay_method")
            ),
        ),
    ),
    "response_method": ChoiceEntry(
        "declaration",
        "Response calculation method",
        _RESPONSE,
        _RESULTS,
        schema_paths=(
            *(
                f"{_SPEC}.formula.{field}"
                for field in (
                    "operation",
                    "input_unit_id",
                    "left_name",
                    "factor",
                    "factor_unit",
                    "intercept",
                    "comparison",
                    "threshold",
                    "gap_hours",
                    "right.name",
                    "right.unit_id",
                    "right.quality",
                    "right.method",
                    "right.window[all].kind",
                    "right.window[interval].kind",
                    "right.window[interval].start_hours",
                    "right.window[interval].end_hours",
                    "right.input.metric_id",
                    "right.input.source_kind",
                    "right.input.assay_method",
                    "right.input.acquisition_selection[unique_eligible_acquisition:v1].policy",
                    "right.input.acquisition_selection[explicit_per_run:v1].policy",
                    "right.input.acquisition_selection[explicit_per_run:v1].bindings.acquisition_id",
                )
            ),
            f"{_SPEC}.calculation[event_value:v1].method",
            f"{_SPEC}.calculation[last:v1].method",
            f"{_SPEC}.calculation[max:v1].method",
            f"{_SPEC}.calculation[min:v1].method",
            f"{_SPEC}.calculation[rate:v1].method",
            f"{_SPEC}.calculation[sample_mean:v1].method",
            *(
                f"{_BALANCE}.calculation[{method}:v1].method"
                for method in (
                    "net_formation",
                    "volumetric_productivity",
                    "yield",
                    "growth_rate_on_amounts",
                    "specific_rate",
                    "mean_specific_rate",
                    "viable_cell_integrals",
                    "closure",
                    "mass_closure",
                )
            ),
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
        schema_paths=(f"{_SPEC}.selection.quality", f"{_BALANCE}.selection.quality"),
    ),
    "response_quantity": ChoiceEntry(
        "declaration",
        "Response named quantity",
        _RESPONSE,
        _RESULTS,
        schema_paths=(f"{_AUTHORING}.quantity",),
    ),
    "response_window": ChoiceEntry.default(
        "Response time window",
        _RESPONSE,
        _RESULTS,
        "response_whole_run",
        1,
        "A response uses the whole run unless you select a time window.",
        _MINIMAL_SPEC_TEST,
        schema_paths=tuple(
            path.replace(_SPEC, spec)
            for spec in (_SPEC, _BALANCE)
            for path in (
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
                f"{_SPEC}.selection.window[event].event[unique_event_kind:v1].policy",
                f"{_SPEC}.selection.window[event].event[unique_event_kind:v1].event_kind",
                f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].policy",
                f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].bindings.event_id",
                f"{_SPEC}.selection.window[event].event[explicit_per_run:v1].bindings.event_kind",
                f"{_SPEC}.selection.window[event_span].kind",
                *(
                    f"{_SPEC}.selection.window[event_span].{edge}{path}"
                    for edge in ("start", "end")
                    for path in (
                        "[unique_event_kind:v1].policy",
                        "[unique_event_kind:v1].event_kind",
                        "[explicit_per_run:v1].policy",
                        "[explicit_per_run:v1].bindings.event_id",
                        "[explicit_per_run:v1].bindings.event_kind",
                    )
                ),
            )
            if spec == _SPEC or "window[event]" not in path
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
}
