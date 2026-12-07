"""Versioned results of balance evaluation stored in analysis history."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, FiniteFloat, model_validator

from app.core.feed_rates import RateBasis
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, Digest, ResponseModel
from app.schemas.retained_inputs import RetainedRateFit, RetainedScalarResult, ScalarOutcomeReason
from app.schemas.run_volumes import VolumeSourceName
from app.schemas.scientific_specs import BalanceMethod

BalanceUnit = Literal["1", "g", "1/h", "g/(g·h)"]
BalanceBasis = Literal["g/g", "mol/mol"]
BalanceResultReason = ScalarOutcomeReason | Literal["solution_deliveries_disjoint"]

_OUTPUTS: dict[BalanceMethod, tuple[BalanceUnit, BalanceBasis | None]] = {
    "net_formation:v1": ("g", None),
    "yield:v1": ("1", "g/g"),
    "growth_rate_on_amounts:v1": ("1/h", None),
    "specific_rate:v1": ("g/(g·h)", None),
    "mean_specific_rate:v1": ("g/(g·h)", None),
    "closure:v1": ("1", "mol/mol"),
    "mass_closure:v1": ("1", "g/g"),
}


def balance_output_identity(method: BalanceMethod) -> tuple[BalanceUnit, BalanceBasis | None]:
    """Return the calculation's fixed result unit and basis."""
    return _OUTPUTS[method]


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


class PooledCounts(ClosedStrict):
    """Counts of pooled instants and underlying readings for an input."""

    groups: Annotated[int, NotAChoice("Counts instants with pooled readings.")] = Field(ge=0)
    readings: Annotated[int, NotAChoice("Counts readings pooled at those instants.")] = Field(ge=0)


class RepeatAdvisory(ClosedStrict):
    """A repeat group whose spread was advisory and whose mean was kept."""

    time_hours: Annotated[FiniteFloat, NotAChoice("Reports the time of the repeat group.")]
    level: Annotated[
        Literal["injections", "aliquots", "samples"], NotAChoice("Identifies the repeat level.")
    ]
    relative_spread: Annotated[str | None, NotAChoice("Reports the computed spread.")]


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
    unit: Annotated[BalanceUnit, NotAChoice("Fixed by the method's output contract.")]
    basis: Annotated[BalanceBasis | None, NotAChoice("Fixed by the method's output contract.")]
    bounds: RetainedBalanceBounds | None = None
    display_value: Annotated[
        FiniteFloat | None, NotAChoice("Reports the shared rounded endpoint, when available.")
    ] = None
    volume_source: Annotated[
        VolumeSourceName | None, NotAChoice("Records the declared volume source.")
    ] = None
    withdrawal_source: Annotated[
        Literal["channel", "samples", "not_supplied"] | None,
        NotAChoice("Records the withdrawal source supplied to the run."),
    ] = None
    deliveries: dict[str, tuple[RetainedRateDelivery, ...]] = Field(default_factory=dict)
    delivered_g: Annotated[
        dict[str, FiniteFloat], NotAChoice("Reports the mass closure's counted solution masses.")
    ] = Field(default_factory=dict)
    ignored_delivered_species: Annotated[
        tuple[str, ...], NotAChoice("Lists delivered species outside the selected inputs.")
    ] = ()
    pooled: dict[str, PooledCounts] = Field(default_factory=dict)
    repeat_advisories: dict[str, tuple[RepeatAdvisory, ...]] = Field(default_factory=dict)
    sample_share_warnings: tuple[RetainedSampleShare, ...] = ()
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
    coverage: Annotated[
        Literal["complete", "partial"] | None, NotAChoice("Reports closure coverage.")
    ] = None
    missing_terms: Annotated[tuple[str, ...], NotAChoice("Names absent closure terms.")] = ()

    @model_validator(mode="after")
    def _consistent_outcome(self) -> Self:
        if (self.unit, self.basis) != balance_output_identity(self.method):
            raise ValueError("Balance output identity must match its method")
        point = self.outcome == "value"
        bounded = self.outcome == "bounded"
        if point != (self.value is not None) or point != (self.reason is None):
            raise ValueError("Only a value outcome carries a point value")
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
