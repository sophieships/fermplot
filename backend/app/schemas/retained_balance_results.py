"""Versioned results of balance evaluation stored in analysis history."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, FiniteFloat, model_validator

from app.core.feed_rates import RateBasis
from app.schemas.balance_result_evidence import (
    BalanceBuckets,
    BalanceRepeatDisagreement,
    BalanceRepeatGroup,
    ClosureCoverage,
    Count,
    RetainedElementClosure,
    RetainedGasTotals,
    RetainedMassClosure,
    RetainedSampleOrderAssumption,
    RetainedVolumeCorrection,
    WithdrawalSourceName,
)
from app.schemas.balance_roles import CellSpecificUnit
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, Digest, ResponseModel
from app.schemas.retained_inputs import RetainedRateFit, RetainedScalarResult
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.schemas.run_volumes import VolumeSourceName
from app.schemas.scientific_specs import BalanceMethod

BalanceUnit = Literal["1", "g", "1/h", "g/(g·h)", "g/(L·h)", "cells·day"] | CellSpecificUnit
BalanceBasis = Literal["g/g", "mol/mol"]
BalanceResultReason = str | None

_OUTPUTS: dict[BalanceMethod, tuple[BalanceUnit, BalanceBasis | None]] = {
    "net_formation:v1": ("g", None),
    "volumetric_productivity:v1": ("g/(L·h)", None),
    "yield:v1": ("1", "g/g"),
    "growth_rate_on_amounts:v1": ("1/h", None),
    "specific_rate:v1": ("g/(g·h)", None),
    "mean_specific_rate:v1": ("g/(g·h)", None),
    "viable_cell_integrals:v1": ("cells·day", None),
    "closure:v1": ("1", "mol/mol"),
    "mass_closure:v1": ("1", "g/g"),
}


def balance_output_identity(
    method: BalanceMethod, unit: str | None = None
) -> tuple[BalanceUnit, BalanceBasis | None]:
    """Return the calculation's result unit and basis."""
    if method in ("specific_rate:v1", "mean_specific_rate:v1"):
        if unit == "pg/cell/day":
            return "pg/cell/day", None
        if unit == "pmol/cell/day":
            return "pmol/cell/day", None
    return _OUTPUTS[method]


def balance_catalog_symbol(symbol: BalanceUnit) -> str:
    """Return the catalog symbol for a balance reporting unit."""
    return "g/L/h" if symbol == "g/(L·h)" else symbol


class ReportedIVCD(ClosedStrict):
    """The change in imported cumulative IVCD over the calculated window."""

    time_hours: Annotated[FiniteFloat, NotAChoice("Records the last imported reading used.")]
    value_cell_days_per_l: Annotated[
        FiniteFloat, NotAChoice("Reports the imported change in calculation units.")
    ]
    reading_times_hours: Annotated[
        tuple[FiniteFloat, ...], NotAChoice("Records the imported readings used at both bounds.")
    ] = Field(default=(), exclude_if=lambda v: not v)


class ViableCellIntegrals(ClosedStrict):
    """Integrated viable cell count and density, with the reported density if available."""

    ivcc_cell_days: Annotated[FiniteFloat, NotAChoice("Reports the computed amount integral.")]
    ivcd_cell_days_per_l: Annotated[
        FiniteFloat, NotAChoice("Reports the computed density integral.")
    ]
    reported: ReportedIVCD | None = None
    reported_reason: Annotated[
        BalanceResultReason, NotAChoice("Explains why an imported IVCD was not compared.")
    ] = Field(default=None, exclude_if=lambda v: v is None)


class RetainedCensoredAssay(ClosedStrict):
    """The retained reporting limit and origin behind a range endpoint."""

    assay_origin: Annotated[str, NotAChoice("Identifies the censored assay.")]
    time_hours: Annotated[FiniteFloat, NotAChoice("Records when the sample was taken.")]
    reporting_limit_g_per_l: Annotated[FiniteFloat, NotAChoice("Records the assay limit.")]


class RetainedBalanceBounds(ClosedStrict):
    """Censoring endpoints and the evidence behind the range."""

    lower: Annotated[FiniteFloat | None, NotAChoice("Reports the computed lower endpoint.")]
    upper: Annotated[FiniteFloat | None, NotAChoice("Reports the computed upper endpoint.")]
    assays: tuple[RetainedCensoredAssay, ...]


class RetainedRateDelivery(ClosedStrict):
    """A solution rate's declared basis and the volume it used."""

    solution: Annotated[str, NotAChoice("Names the delivered solution.")]
    rate_basis: Annotated[RateBasis, NotAChoice("Records the basis declared on the solution.")]
    initial_volume_l: Annotated[FiniteFloat | None, NotAChoice("Reports the starting volume.")]


class RetainedSampleShare(ClosedStrict):
    """A recorded draw whose fraction of the working volume exceeds the advisory."""

    time_hours: Annotated[FiniteFloat, NotAChoice("Reports the time of the withdrawal.")]
    share: Annotated[FiniteFloat, NotAChoice("Reports the computed volume fraction.")]


class ProductivityEvidence(ClosedStrict):
    """The sampling share, turnaround convention and selected production start."""

    sample_share: Annotated[
        FiniteFloat | None, NotAChoice("Reports the analytical sample fraction when known.")
    ]
    turnaround_label: Annotated[
        Literal["excludes turnaround"] | None, NotAChoice("Repeats the variant's time basis.")
    ] = None
    start_event_id: Annotated[UUID | None, NotAChoice("Records the selected start event.")] = None
    start_event_kind: Annotated[str | None, NotAChoice("Describes the selected start event.")] = (
        None
    )


@choice_bearing()
class RetainedBalanceResult(ClosedStrict, ResponseModel):
    """The balance outcome and the evidence displayed with it."""

    schema_version: Annotated[Literal[2], NotAChoice("Identifies the result format.")]
    run_id: Annotated[UUID, NotAChoice("Identifies the evaluated run.")]
    method: Annotated[BalanceMethod, NotAChoice("Repeats the method chosen in the spec.")]
    implementation_digest: Annotated[Digest, NotAChoice("Identifies the executing method.")]
    outcome: Annotated[
        Literal["value", "missing", "incompatible", "ambiguous", "bounded"],
        NotAChoice("Reports the evaluator outcome."),
    ]
    value: Annotated[FiniteFloat | None, NotAChoice("Reports the evaluated point value.")] = None
    reason: Annotated[BalanceResultReason, NotAChoice("Explains the outcome.")] = None
    message: Annotated[str | None, NotAChoice("Explains a refusal in context.")] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    role: Annotated[str | None, NotAChoice("Identifies the input that decided the refusal.")] = None
    time_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the refusal time.")] = None
    segment_start_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the refused start.")] = (
        None
    )
    segment_end_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the refused end.")] = None
    actual_start_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the actual start.")] = (
        None
    )
    actual_end_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the actual end.")] = None
    species: Annotated[str | None, NotAChoice("Identifies the species in the refusal.")] = None
    inoculation_event_count: Annotated[
        Count | None, NotAChoice("Counts the run's inoculation events.")
    ] = None
    sources: Annotated[tuple[str, ...], NotAChoice("Identifies the sources in the refusal.")] = ()
    solution: Annotated[str | None, NotAChoice("Identifies the solution in the refusal.")] = None
    size_g: Annotated[FiniteFloat | None, NotAChoice("Reports the size of the refused step.")] = (
        None
    )
    evaluator_version: Annotated[int, NotAChoice("Identifies the evaluator generation.")]
    unit: Annotated[BalanceUnit, NotAChoice("Records the calculated result unit.")]
    basis: Annotated[BalanceBasis | None, NotAChoice("Fixed by the method's output contract.")]
    bounds: RetainedBalanceBounds | None = None
    display_value: Annotated[
        FiniteFloat | None, NotAChoice("Reports the shared rounded endpoint, when available.")
    ] = None
    volume_source: Annotated[
        VolumeSourceName | None, NotAChoice("Records the declared volume source.")
    ] = None
    withdrawal_source: Annotated[
        WithdrawalSourceName | None,
        NotAChoice("Records the withdrawal source supplied to the run."),
    ] = None
    deliveries: dict[str, tuple[RetainedRateDelivery, ...]] = Field(default_factory=dict)
    ignored_delivered_species: Annotated[
        tuple[str, ...], NotAChoice("Lists delivered species outside the selected inputs.")
    ] = ()
    accounting: Annotated[dict[str, BalanceBuckets], NotAChoice("Counts observation outcomes.")]
    unread_inputs: Annotated[
        tuple[str, ...], NotAChoice("Names inputs skipped by evaluation.")
    ] = ()
    repeat_groups: Annotated[
        dict[str, tuple[BalanceRepeatGroup, ...]], NotAChoice("Reports the pooled assay evidence.")
    ] = Field(default_factory=dict)
    repeat_disagreements: Annotated[
        dict[str, tuple[BalanceRepeatDisagreement, ...]],
        NotAChoice("Reports repeat disagreements."),
    ] = Field(default_factory=dict)
    calibrations: dict[str, RunCalibrationRead] = Field(default_factory=dict)
    opening_amount: OpeningAmountEvidence | None = None
    volume_correction: Annotated[
        RetainedVolumeCorrection | None, NotAChoice("Reports the working volume correction.")
    ] = None
    operation_mode: Annotated[str | None, NotAChoice("Records the mode declared on the run.")] = (
        None
    )
    sample_share_warnings: tuple[RetainedSampleShare, ...] = ()
    sample_order_assumption: Annotated[
        RetainedSampleOrderAssumption | None,
        NotAChoice("Records the applied sample order default."),
    ] = None
    volume_warning: Annotated[str | None, NotAChoice("Reports a volume advisory.")] = None
    fit: RetainedRateFit | None = None
    interval_covers: Annotated[
        Literal["scatter_about_fit"] | None,
        NotAChoice("Identifies the error represented by the interval."),
    ] = None
    interval_withheld: Annotated[
        Literal["not_propagated_through_balance"] | None,
        NotAChoice("Explains why uncertainty was withheld."),
    ] = None
    coverage: Annotated[ClosureCoverage | None, NotAChoice("Reports closure coverage.")] = None
    missing_terms: Annotated[tuple[str, ...], NotAChoice("Names absent closure terms.")] = ()
    closure: Annotated[RetainedElementClosure | None, NotAChoice("Reports the element ledger.")] = (
        None
    )
    mass_closure: Annotated[RetainedMassClosure | None, NotAChoice("Reports the mass ledger.")] = (
        None
    )
    gas: Annotated[RetainedGasTotals | None, NotAChoice("Reports the gas exchange evidence.")] = (
        None
    )
    viable_cell_integrals: Annotated[
        ViableCellIntegrals | None, NotAChoice("Reports the integrated count and density.")
    ] = Field(default=None, exclude_if=lambda v: v is None)

    productivity: Annotated[
        ProductivityEvidence | None, NotAChoice("Reports the productivity definition and share.")
    ] = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _consistent_outcome(self) -> Self:
        if (self.unit, self.basis) != balance_output_identity(self.method, self.unit):
            raise ValueError("Balance output identity must match its method")
        point = self.outcome == "value"
        bounded = self.outcome == "bounded"
        if point != (self.value is not None) or point != (self.reason is None):
            raise ValueError("Only a value outcome carries a point value")
        if (self.viable_cell_integrals is not None) != (
            point and self.method == "viable_cell_integrals:v1"
        ) or (
            self.viable_cell_integrals is not None
            and self.viable_cell_integrals.ivcc_cell_days != self.value
        ):
            raise ValueError("Viable cell integrals require a matching point outcome")
        if bounded != (self.bounds is not None) or (not bounded and self.display_value is not None):
            raise ValueError("Only a bounded outcome carries censoring bounds")
        if self.bounds is not None and (
            self.reason != "residual_below_quantification_limit"
            or (self.display_value is not None and None in (self.bounds.lower, self.bounds.upper))
            or (
                self.bounds.lower is not None
                and self.bounds.upper is not None
                and self.bounds.lower > self.bounds.upper
            )
        ):
            raise ValueError("Balance censoring bounds and display value must agree")
        if (self.coverage == "partial") != bool(self.missing_terms) or (
            self.coverage == "partial"
            and (self.outcome != "missing" or self.reason != "partial_coverage")
        ):
            raise ValueError("Partial closures require missing terms and a missing outcome")
        return self


RetainedResponseResult = RetainedScalarResult | RetainedBalanceResult
