"""Analysis choices for reactor balances and run withdrawals."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEntry, ChoiceLevel, DefaultRule
from app.core.opening_amount_rules import (
    OPENING_ASSAY_MAX_HOURS,
    OPENING_ASSAY_RULE,
    OPENING_ASSAY_VERSION,
    SUPPLIED_LATER_RULE,
    SUPPLIED_LATER_VERSION,
)
from app.core.sample_order import SAMPLE_ORDER_DEFAULT_RULE, SAMPLE_ORDER_DEFAULT_VERSION
from app.core.withdrawal_kinds import (
    SAMPLE_SHARE_WARNING,
    SAMPLE_SHARE_WARNING_RULE,
    SAMPLE_SHARE_WARNING_VERSION,
    WITHDRAWAL_KIND_RULE,
    WITHDRAWAL_KIND_VERSION,
)

BalanceChoiceKey = Literal[
    "addition_kind",
    "balance_parameters",
    "feed_rate_basis",
    "opening_assay_window",
    "opening_substrate_supplied_later",
    "opening_zero_declaration",
    "sample_order",
    "gas_source",
    "gas_volume_basis",
    "working_volume_source",
    "gas_and_evaporation",
    "evaporation",
    "off_gas_oxygen_drop",
    "off_gas_mass_basis_tolerance",
    "sample_share_warning",
    "solution_density",
    "withdrawal_kind",
    "specific_rate_direction",
    "specific_rate_knots",
    "balance_repeat_mean",
    "balance_repeat_limit",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_RUN: frozenset[ChoiceLevel] = frozenset({"run"})

OXYGEN_DROP_MIN = 0.0005
MASS_BASIS_RELATIVE_TOLERANCE = 0.01
BALANCE_REPEAT_MEAN_RULE = "balance_repeat_mean"
BALANCE_REPEAT_MEAN_VERSION = 1
REPEAT_ADVISORY_THRESHOLD = 0.10

_GAS = "RunGasSourceDeclare"
_VOLUME = "RunVolumeSourceDeclare"
_SPEC = "ScientificSpecV2"
_EXCHANGE_ROLES = ("oxygen_uptake", "carbon_dioxide_release")
_GAS_INPUT_FIELDS = (
    "metric_id",
    "source_kind",
    "acquisition_selection[unique_eligible_acquisition:v1].policy",
    "acquisition_selection[explicit_per_run:v1].policy",
    "acquisition_selection[explicit_per_run:v1].bindings.acquisition_id",
    "assay_method",
)

BALANCE_CHOICES: Mapping[BalanceChoiceKey, ChoiceEntry] = {
    "balance_repeat_limit": ChoiceEntry(
        "declaration",
        "Assay repeat acceptance limit",
        frozenset({"organisation"}),
        frozenset({"response_results"}),
        schema_paths=("PilotMetricApproval.repeat_limit",),
    ),
    "balance_repeat_mean": ChoiceEntry.default(
        "Average balance assay repeats",
        _FIXED,
        frozenset({"response_results"}),
        BALANCE_REPEAT_MEAN_RULE,
        BALANCE_REPEAT_MEAN_VERSION,
        "Average injections, then aliquots, then samples at one time. "
        "Withhold above a supplied relative spread limit or warn above "
        f"{REPEAT_ADVISORY_THRESHOLD:.0%} when no limit is supplied.",
        "tests/test_balance_repeats.py::test_repeat_injections_supply_one_balance_value",
        facts=("observation_times", "sample_identity"),
    ),
    "balance_parameters": ChoiceEntry(
        "declaration",
        "Balance calculation parameters and closure declarations",
        frozenset({"response"}),
        frozenset({"response_results"}),
        schema_paths=tuple(
            f"{_SPEC}.{path}"
            for path in (
                *(
                    f"calculation[{method}:v1].parameters.max_bracket_gap_hours"
                    for method in (
                        "net_formation",
                        "yield",
                        "growth_rate_on_amounts",
                        "specific_rate",
                        "mean_specific_rate",
                        "closure",
                        "mass_closure",
                    )
                ),
                "calculation[closure:v1].parameters.element",
                *(
                    f"calculation[mass_closure:v1].parameters.{field}"
                    for field in (
                        "volume_source",
                        "volume_reading",
                        "tare_g",
                        "density[ClosureDensityConstant].constant",
                        "density[ClosureDensityConstant].source",
                        "density[ClosureDensityValue].g_per_l",
                        "density[ClosureDensityValue].window.kind",
                        "density[ClosureDensityValue].window.start_hours",
                        "density[ClosureDensityValue].window.end_hours",
                    )
                ),
                "species.sort",
                "absent_gases",
                "gas[composition].form",
                "gas[composition].lines.flow_basis",
                "gas[composition].lines.fraction_basis",
                "gas[composition].lines.oxygen[GasConstant].constant",
                "gas[composition].lines.carbon_dioxide[GasConstant].constant",
                "gas[composition].lines.inert[GasConstant].constant",
                "gas[composition].outlet.fraction_basis",
                "gas[composition].outlet.flow.basis",
                "gas[composition].outlet.inert.gas",
                "gas[rates].form",
                "gas[totals].form",
                *(
                    f"gas[{form}].{role}.sign"
                    for form in ("rates", "totals")
                    for role in _EXCHANGE_ROLES
                ),
                *(
                    f"gas[rates].{role}.divided_by[GasConstant].constant"
                    for role in _EXCHANGE_ROLES
                ),
            )
        ),
    ),
    "specific_rate_direction": ChoiceEntry(
        "declaration",
        "Formation or consumption for fitted and mean specific rates",
        frozenset({"response"}),
        frozenset({"response_results"}),
        schema_paths=tuple(
            f"{_SPEC}.calculation[{method}:v1].parameters.direction"
            for method in ("specific_rate", "mean_specific_rate")
        ),
    ),
    "specific_rate_knots": ChoiceEntry(
        "guarantee",
        "Specific rates integrate in-vessel biomass by trapezoid at volume and biomass readings. "
        "The mean uses the net amount and total exposure. The fit uses equal weights, "
        "an intercept and at least three species observations.",
        _FIXED,
        frozenset({"response_results"}),
        enforced_by=(
            "tests/test_scientific_specific_rates.py::test_fitted_specific_rate_reads_exposure_at_species_observations",
            "tests/test_scientific_specific_rates.py::test_two_species_observations_have_a_mean_specific_rate_only",
            "tests/test_scientific_specific_rates.py::test_specific_rate_exposure_follows_the_lower_volume_after_a_sample",
        ),
    ),
    "addition_kind": ChoiceEntry(
        "declaration",
        "Solution addition kind",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=("AdditionDeclare.kind",),
    ),
    "feed_rate_basis": ChoiceEntry(
        "declaration",
        "Feed rate basis",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=("RunSolutionDeclare.rate_basis",),
    ),
    "solution_density": ChoiceEntry(
        "declaration",
        "Solution density",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=tuple(
            f"RunSolutionDeclare.{path}"
            for path in (
                "density.form",
                "density.g_per_l",
                "lines[species].density.form",
                "lines[species].density.g_per_l",
            )
        ),
    ),
    "opening_assay_window": ChoiceEntry.default(
        "Opening assay window",
        _FIXED,
        frozenset({"response_results"}),
        OPENING_ASSAY_RULE,
        OPENING_ASSAY_VERSION,
        "Use the first admitted assay from inoculation through "
        f"{OPENING_ASSAY_MAX_HOURS} h after it.",
        "tests/test_run_opening_amounts.py::test_formation_uses_the_opening_assay_and_its_volume",
        facts=("event_times", "observation_times"),
    ),
    "opening_substrate_supplied_later": ChoiceEntry.default(
        "Substrate first supplied after inoculation",
        _FIXED,
        frozenset({"response_results"}),
        SUPPLIED_LATER_RULE,
        SUPPLIED_LATER_VERSION,
        "Open at zero when the first substrate supply is after inoculation and no assay "
        "or declaration establishes opening inventory.",
        "tests/test_run_opening_amounts.py::test_substrate_supplied_later_opens_at_zero",
    ),
    "opening_zero_declaration": ChoiceEntry(
        "declaration",
        "Zero opening amount",
        frozenset({"experiment", "run"}),
        frozenset({"response_results"}),
        schema_paths=("RunOpeningAmountDeclare.species", "RunOpeningAmountDeclare.reason"),
    ),
    "sample_order": ChoiceEntry.default(
        "Sample order",
        _RUN,
        frozenset({"response_results", "display"}),
        SAMPLE_ORDER_DEFAULT_RULE,
        SAMPLE_ORDER_DEFAULT_VERSION,
        "A volume reading precedes any sample at its time unless the source declares otherwise.",
        "tests/test_run_balance_order.py::test_balance_reads_sample_order_from_the_volume_profile",
        schema_paths=("SourceProfileProposal.sample_order", "SourceProfileCreate.sample_order"),
    ),
    "gas_source": ChoiceEntry(
        "declaration",
        "Off-gas source",
        _RUN,
        frozenset({"display"}),
        schema_paths=(
            *(
                f"{_GAS}.gas.{path}"
                for path in (
                    "form",
                    "lines.flow_basis",
                    "lines.fraction_basis",
                    "lines.oxygen[GasConstant].constant",
                    "lines.carbon_dioxide[GasConstant].constant",
                    "lines.inert[GasConstant].constant",
                    "outlet.fraction_basis",
                    "outlet.flow.basis",
                    "outlet.inert.gas",
                )
            ),
            *(
                f"{_GAS}.gas.{path}.{field}"
                for path in (
                    "lines.flow",
                    "lines.oxygen[SpecInput]",
                    "lines.carbon_dioxide[SpecInput]",
                    "lines.inert[SpecInput]",
                    "lines.water",
                    "outlet.oxygen",
                    "outlet.carbon_dioxide",
                    "outlet.flow.flow",
                    "outlet.inert.fraction",
                    "outlet.water",
                )
                for field in _GAS_INPUT_FIELDS
            ),
        ),
    ),
    "gas_volume_basis": ChoiceEntry(
        "declaration",
        "Off-gas working volume basis",
        _RUN,
        frozenset({"display"}),
        schema_paths=(f"{_GAS}.volume_l",),
    ),
    "working_volume_source": ChoiceEntry(
        "declaration",
        "Working volume source",
        _RUN,
        frozenset({"response_results", "display"}),
        schema_paths=tuple(
            f"{_VOLUME}.{path}"
            for path in (
                "source",
                "metric_id",
                "reading",
                "broth_mass_tared",
                "density[series].form",
                "density[series].metric_id",
                "density[value].form",
                "density[value].g_per_l",
                "density[value].start_hours",
                "density[value].end_hours",
                "density[constant].form",
                "density[constant].g_per_l",
            )
        ),
    ),
    "gas_and_evaporation": ChoiceEntry(
        "declaration",
        "Gas and evaporation in reconstructed volume",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=(f"{_VOLUME}.gas_and_evaporation",),
    ),
    "evaporation": ChoiceEntry(
        "declaration",
        "Evaporation",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=(
            f"{_VOLUME}.evaporation[series].form",
            f"{_VOLUME}.evaporation[series].metric_id",
            f"{_VOLUME}.evaporation[constant].form",
            f"{_VOLUME}.evaporation[constant].g_per_h",
        ),
    ),
    "off_gas_oxygen_drop": ChoiceEntry.default(
        "Minimum oxygen drop for RQ",
        _FIXED,
        frozenset({"display"}),
        "off_gas_oxygen_drop",
        1,
        "Hide RQ when the oxygen drop is below 0.05 percentage points.",
        "tests/test_off_gas_rates.py::test_rq_oxygen_drop_threshold",
    ),
    "off_gas_mass_basis_tolerance": ChoiceEntry.default(
        "Reported RQ mass-basis tolerance",
        _FIXED,
        frozenset({"display"}),
        "off_gas_mass_basis_tolerance",
        1,
        "Flag a reported RQ within 1% of the molar RQ scaled by 44.01/32.00.",
        "tests/test_off_gas_rates.py::test_reported_rq_mass_basis",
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
}
