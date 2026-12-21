"""Retained ledgers, input counts and repeat evidence for balance results."""

from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import Field, FiniteFloat

from app.core.assay_rows import Censoring
from app.core.quality import MeasurementQuality
from app.schemas.choice_coverage import NotAChoice
from app.schemas.gas_specs import InertGas
from app.schemas.run_volumes import VolumeSourceName
from app.schemas.scientific_specs import TiterPartner

WithdrawalSourceName = Literal["channel", "samples", "not_supplied"]
ClosureCoverage = Literal["complete", "partial"]
Count = Annotated[int, Field(ge=0)]


class BalanceBuckets(TypedDict):
    """Mutually exclusive observation buckets and separate pooling counts."""

    quality_excluded: Count
    missing_value: Count
    untimed: Count
    outside_window: Count
    non_finite: Count
    included: Count
    nonpositive: Count
    pooled_groups: Count
    pooled_readings: Count


class RetainedSampleOrderAssumption(TypedDict):
    """The default sample order rule used for coincident readings."""

    coincident_sample_times: Count
    coincident_addition_times: NotRequired[Annotated[Count, Field(exclude_if=lambda v: v == 0)]]
    rule_id: str
    rule_version: Count


class RepeatReading(TypedDict):
    """An original assay observation that participated in a repeat calculation."""

    origin_id: str
    acquisition_id: UUID
    quality: MeasurementQuality
    value: FiniteFloat
    time_hours: FiniteFloat
    titer_partner: TiterPartner | None
    censoring: Censoring | None
    sample_id: UUID
    sample_code: str
    aliquot: str | None
    injection: str | None


class BalanceRepeatGroup(TypedDict):
    """A pooled value with its contributing readings."""

    time_hours: FiniteFloat
    value: FiniteFloat
    readings: tuple[RepeatReading, ...]


class BalanceRepeatDisagreement(TypedDict):
    """A repeat spread that triggered an advisory or withheld the result."""

    time_hours: FiniteFloat
    level: Literal["injections", "aliquots", "samples"]
    readings: tuple[RepeatReading, ...]
    relative_spread: FiniteFloat | str | None
    threshold: Annotated[FiniteFloat, NotAChoice("Records the effective repeat threshold.")]
    withheld: Annotated[bool, NotAChoice("Records whether the acceptance limit applied.")]


class RetainedVolumeCorrection(TypedDict):
    """Terms used to reconstruct working volume."""

    carbon_dioxide_out_g: FiniteFloat
    oxygen_in_g: FiniteFloat
    evaporation_g: FiniteFloat
    density_g_per_l: FiniteFloat


class _ClosureLedger(TypedDict):
    """Common time, source and coverage evidence for both closures."""

    start_hours: FiniteFloat
    end_hours: FiniteFloat
    withdrawal_source: Annotated[WithdrawalSourceName, NotAChoice("Records the source used.")]
    volume_source: Annotated[VolumeSourceName, NotAChoice("Records the source used.")]
    coverage: ClosureCoverage
    missing_terms: tuple[str, ...]


class ClosureTerms(TypedDict):
    """One species' contribution in moles of the element."""

    start_mol: FiniteFloat
    end_mol: FiniteFloat
    delivered_mol: FiniteFloat
    withdrawn_mol: FiniteFloat
    removed_mol: FiniteFloat


class RetainedClosureTotals(TypedDict):
    """The balances with and without unassayed ingredients left out of the main closure."""

    in_mol: FiniteFloat
    out_mol: FiniteFloat
    oxygen_mol: FiniteFloat
    accumulated_mol: FiniteFloat
    unaccounted_mol: FiniteFloat
    closure: FiniteFloat | None
    closure_withheld: str | None
    left_out_mol: FiniteFloat
    closure_if_used: FiniteFloat | None
    closure_if_used_withheld: str | None
    unaccounted_if_used_mol: FiniteFloat


class ClosureIngredient(TypedDict):
    """An unassayed ingredient or the grouped minor ingredients."""

    species: tuple[str, ...]
    mass_g: FiniteFloat
    amount_mol: FiniteFloat
    share_of_in: FiniteFloat


class ClosureRefusal(TypedDict):
    """The refusal at one through-run closure endpoint."""

    reason: str
    channel: str | None
    species: str | None
    time_hours: FiniteFloat | None
    segment_start_hours: FiniteFloat | None
    segment_end_hours: FiniteFloat | None
    run_id: UUID | None
    solution: str | None
    inoculation_event_count: Count | None
    sources: tuple[str, ...]
    size_g: FiniteFloat | None


class ClosureEndpoint(TypedDict):
    """The outcome from the first shared time to this endpoint."""

    end_hours: FiniteFloat
    totals: RetainedClosureTotals | ClosureRefusal


class RetainedElementClosure(_ClosureLedger):
    """Element closure with its contributions, totals and through-run outcomes."""

    element: Annotated[
        Literal["carbon", "nitrogen", "electrons"], NotAChoice("Repeats the element in the spec.")
    ]
    totals: RetainedClosureTotals
    terms: dict[str, ClosureTerms]
    basis: Annotated[
        dict[str, Literal["broth", "liquid"]],
        NotAChoice("Records the basis used for each species."),
    ]
    unassayed_share: FiniteFloat
    left_out: tuple[ClosureIngredient, ...]
    minor_ingredients: ClosureIngredient | None
    not_counted: dict[str, FiniteFloat]
    through_run: tuple[ClosureEndpoint, ...]


class RetainedMassClosure(_ClosureLedger):
    """The complete broth mass ledger and its evaluated closure."""

    start_mass_g: FiniteFloat
    delivered_g: dict[str, FiniteFloat]
    net_oxygen_uptake_g: FiniteFloat | None
    net_carbon_dioxide_release_g: FiniteFloat | None
    sampled_g: FiniteFloat
    removed_g: FiniteFloat
    measured_end_mass_g: FiniteFloat
    missing_outflow_terms: tuple[str, ...]
    calculated_end_mass_g: FiniteFloat
    closure: FiniteFloat
    unaccounted_g: FiniteFloat


class RetainedGasSeries(TypedDict):
    """Cumulative gas amounts on their integration knots."""

    times_hours: tuple[FiniteFloat, ...]
    values: tuple[FiniteFloat, ...]


class NegativeGasSpan(TypedDict):
    """A span of reversed net exchange."""

    start_hours: FiniteFloat
    end_hours: FiniteFloat
    amount_g: FiniteFloat


class RetainedGasTotals(TypedDict):
    """Gas exchange series, reversals and the declared or resolved gas sources."""

    form: Annotated[
        Literal["composition", "rates", "totals"], NotAChoice("Records the gas form used.")
    ]
    outlet_flow_method: Annotated[
        Literal["measured", "inert_ratio", "remainder"] | None,
        NotAChoice("Records how outlet flow was resolved."),
    ]
    inert_gas: Annotated[InertGas | None, NotAChoice("Records the inert gas used.")]
    setpoint_lines: tuple[str, ...]
    net_oxygen_uptake_g: RetainedGasSeries
    net_carbon_dioxide_release_g: RetainedGasSeries
    oxygen_given_back: tuple[NegativeGasSpan, ...]
    carbon_dioxide_taken_up: tuple[NegativeGasSpan, ...]
