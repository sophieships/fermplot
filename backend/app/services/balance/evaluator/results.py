"""Evidence and refusal outcomes for version 2 reactor balance methods."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import Literal
from uuid import UUID

from app.schemas.retained_balance import RunFactRefusal
from app.schemas.retained_balance_results import (
    BalanceUnit,
    ProductivityEvidence,
    ViableCellIntegrals,
)
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_gas import GAS_SOURCE_INVALID, GAS_SOURCE_MISSING
from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.schemas.scientific_specs import BalanceMethod
from app.services.balance.evaluator.repeats import RepeatDisagreement, RepeatGroup
from app.services.balance.kernel import (
    ElementClosure,
    GasTotals,
    MassClosure,
    RateDeliveryEvidence,
    ReactorRecord,
    RebuiltVolumeCorrection,
    Refusal,
    RefusalReason,
    SampleOrderAssumption,
    SampleShareWarning,
    VolumeSource,
    WithdrawalSource,
)
from app.services.scientific_methods import (
    EVALUATOR_VERSION,
    IMPLEMENTATION_DIGEST,
    Outcome,
    RateFitEvidence,
    RateObservationAccounting,
    ReasonCode,
)

IntervalCovers = Literal["scatter_about_fit"]
IntervalWithheld = Literal["not_propagated_through_balance"]
NO_CALIBRATIONS: Mapping[UUID, RunCalibrationRead] = MappingProxyType({})
RUN_FACT_METRIC_UNAPPROVED = "run_fact_metric_unapproved"
RUN_FACT_ACQUISITION_NONE = "run_fact_acquisition_none"
RUN_FACT_ACQUISITION_AMBIGUOUS = "run_fact_acquisition_ambiguous"
RUN_FACT_GAS_CONFLICT = "run_fact_gas_conflict"


class BalanceReason(StrEnum):
    """A reason specific to balance evaluation."""

    PARTIAL_COVERAGE = ReasonCode.PARTIAL_COVERAGE
    CALIBRATION_MISSING = ReasonCode.CALIBRATION_MISSING
    RESIDUAL_BELOW_QUANTIFICATION_LIMIT = ReasonCode.RESIDUAL_BELOW_QUANTIFICATION_LIMIT
    REPEATS_DISAGREE = ReasonCode.REPEATS_DISAGREE


class BalanceOutcome(StrEnum):
    """A balance outcome that can carry bounds instead of a scalar."""

    BOUNDED = "bounded"


@dataclass(frozen=True, slots=True)
class BalanceInputAccounting(RateObservationAccounting):
    """Input buckets and the number of pooled times and their underlying readings."""

    pooled_groups: int = 0
    pooled_readings: int = 0


@dataclass(frozen=True, slots=True)
class CensoredAssay:
    """The origin and reporting limit of a left-censored substrate reading."""

    assay_origin: str
    time_hours: float
    reporting_limit_g_per_l: float


@dataclass(frozen=True, slots=True)
class CensoredBounds:
    """A balance range and its censored assays. ``None`` means an unbounded endpoint."""

    lower: float | None
    upper: float | None
    assays: tuple[CensoredAssay, ...]

    @property
    def display_value(self) -> float | None:
        """Return the rounded value when both endpoints display alike and it is a finite number."""
        if self.lower is None or self.upper is None:
            return None
        lower, upper = (_round_for_display(end) for end in (self.lower, self.upper))
        return lower if lower == upper and isfinite(lower) else None


def _round_for_display(value: float) -> float:
    exact = Decimal.from_float(value)
    place = Decimal(1).scaleb(exact.adjusted() - 3)
    return float(exact.quantize(place, rounding=ROUND_HALF_UP))


_REFUSAL_OUTCOME: Mapping[str, Outcome] = {
    RefusalReason.NO_VOLUME_CHANNEL: Outcome.MISSING,
    RefusalReason.BROTH_DENSITY_MISSING: Outcome.MISSING,
    RefusalReason.NO_ONLINE_BRACKET: Outcome.MISSING,
    RefusalReason.BRACKET_TOO_WIDE: Outcome.MISSING,
    RefusalReason.INSUFFICIENT_OBSERVATIONS: Outcome.MISSING,
    RefusalReason.NO_SHARED_INTERVAL: Outcome.MISSING,
    RefusalReason.INOCULATION_EVENT_MISSING: Outcome.MISSING,
    RefusalReason.OPENING_AMOUNT_MISSING: Outcome.MISSING,
    RefusalReason.PRODUCTIVITY_OUTFLOW_MISSING: Outcome.INCOMPATIBLE,
    RefusalReason.FINAL_HARVEST_WITHDRAWAL_MISSING: Outcome.MISSING,
    RefusalReason.ANALYTICAL_WITHDRAWAL_MISSING: Outcome.MISSING,
    RefusalReason.LIQUID_FRACTION_MISSING: Outcome.MISSING,
    RefusalReason.NON_POSITIVE_AMOUNT: Outcome.MISSING,
    RefusalReason.NO_OFFLINE_BRACKET: Outcome.MISSING,
    RefusalReason.GAS_BASIS_UNRESOLVED: Outcome.MISSING,
    RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE: Outcome.MISSING,
    RefusalReason.NON_POSITIVE_CONSUMPTION: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_VOLUME: Outcome.INCOMPATIBLE,
    RefusalReason.DECREASING_COUNTER: Outcome.INCOMPATIBLE,
    RefusalReason.GASSED_LEVEL: Outcome.INCOMPATIBLE,
    RefusalReason.OUT_OF_RANGE: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_OUTLET_INERT: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_INPUT: Outcome.INCOMPATIBLE,
    RefusalReason.END_MASS_NOT_INDEPENDENT: Outcome.INCOMPATIBLE,
    RefusalReason.BOTTLE_REVERSAL: Outcome.INCOMPATIBLE,
    RefusalReason.DELIVERED_TWICE: Outcome.AMBIGUOUS,
    RefusalReason.REPEATED_TIME: Outcome.AMBIGUOUS,
    ReasonCode.SOLUTION_DELIVERIES_DISJOINT: Outcome.MISSING,
    RUN_FACT_ACQUISITION_NONE: Outcome.MISSING,
    RUN_FACT_ACQUISITION_AMBIGUOUS: Outcome.AMBIGUOUS,
    RUN_FACT_METRIC_UNAPPROVED: Outcome.INCOMPATIBLE,
    RUN_FACT_GAS_CONFLICT: Outcome.INCOMPATIBLE,
    GAS_SOURCE_MISSING: Outcome.MISSING,
    GAS_SOURCE_INVALID: Outcome.INCOMPATIBLE,
}


@dataclass(frozen=True, slots=True)
class BalanceReduction:
    """One method's reduced value and evidence before input accounting is attached."""

    outcome: Outcome | BalanceOutcome
    value: float | None
    start_hours: float | None
    end_hours: float | None
    reason: ReasonCode | BalanceReason | None = None
    fit: RateFitEvidence | None = None
    opening_amount: OpeningAmountEvidence | None = None
    volume_correction: RebuiltVolumeCorrection | None = None
    volume_warning: str | None = None
    bounds: CensoredBounds | None = None
    sample_share_warnings: tuple[SampleShareWarning, ...] = ()
    productivity: ProductivityEvidence | None = None
    viable_cell_integrals: ViableCellIntegrals | None = None


@dataclass(frozen=True, slots=True)
class BalanceResult:
    """The outcome of one balance method on one run.

    ``accounting`` holds every input's buckets in the evaluator's order, by role or by
    species entry key. ``role`` and ``time_hours`` are the input and time that decided a
    non-value, when known; a segment wider than the cap has the readings that bound it,
    ``segment_start_hours`` and ``segment_end_hours``, in place of a time.
    ``actual_start_hours`` and ``actual_end_hours`` are the first and last observation the
    value spans. A growth rate's ``fit`` has the slope's standard error, whose interval
    covers only the scatter of the corrected log amounts about the fit, not volume or assay
    error (``interval_covers``). ``interval_withheld`` explains why a method omits a
    confidence interval. ``bounds`` describes a range due to censoring, and
    ``display_value`` holds its common rounded value when available. ``closure`` and
    ``mass_closure`` hold the counted terms, and
    a partial one is ``partial_coverage`` with no value; ``gas`` holds the totals its gas
    form gave. ``calibrations`` holds each calibration used, by optical density input key.
    ``repeat_groups`` holds pooled values and their readings. ``repeat_disagreements``
    holds groups over their spread threshold, by input key.
    """

    run_id: UUID
    method: BalanceMethod
    outcome: Outcome | BalanceOutcome
    accounting: Mapping[str, BalanceInputAccounting]
    value: float | None = None
    reason: ReasonCode | RefusalReason | BalanceReason | str | None = None
    message: str | None = None
    role: str | None = None
    time_hours: float | None = None
    segment_start_hours: float | None = None
    segment_end_hours: float | None = None
    actual_start_hours: float | None = None
    actual_end_hours: float | None = None
    fit: RateFitEvidence | None = None
    closure: ElementClosure | None = None
    mass_closure: MassClosure | None = None
    gas: GasTotals | None = None
    productivity: ProductivityEvidence | None = None
    unit: BalanceUnit | None = None
    viable_cell_integrals: ViableCellIntegrals | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None
    evaluator_version: int = EVALUATOR_VERSION
    implementation_digest: str = IMPLEMENTATION_DIGEST
    calibrations: Mapping[str, RunCalibrationRead] = MappingProxyType({})
    opening_amount: OpeningAmountEvidence | None = None
    volume_correction: RebuiltVolumeCorrection | None = None
    volume_warning: str | None = None
    species: str | None = None
    inoculation_event_count: int | None = None
    bounds: CensoredBounds | None = None
    display_value: float | None = None
    volume_source: VolumeSource | None = None
    withdrawal_source: WithdrawalSource | None = None
    deliveries: Mapping[str, tuple[RateDeliveryEvidence, ...]] = MappingProxyType({})
    sample_share_warnings: tuple[SampleShareWarning, ...] = ()
    ignored_delivered_species: tuple[str, ...] = ()
    operation_mode: str | None = None
    sources: tuple[str, ...] = ()
    solution: str | None = None
    size_g: float | None = None
    repeat_groups: Mapping[str, tuple[RepeatGroup, ...]] = MappingProxyType({})
    repeat_disagreements: Mapping[str, tuple[RepeatDisagreement, ...]] = MappingProxyType({})
    sample_order_assumption: SampleOrderAssumption | None = None
    unread_inputs: tuple[str, ...] = ()


def account_for_record(result: BalanceResult, record: ReactorRecord) -> BalanceResult:
    """Attach the admitted sources of volume, withdrawals and deliveries."""
    return replace(
        result,
        volume_source=record.volume.source if record.volume is not None else None,
        withdrawal_source=record.withdrawal_source,
        deliveries={
            **dict.fromkeys(record.delivered_g, ()),
            **{key: delivery.evidence for key, delivery in record.solution_deliveries.items()},
        },
        ignored_delivered_species=record.ignored_delivered_species,
        sample_order_assumption=record.sample_order_assumption,
    )


def refused(result: BalanceResult, refusal: Refusal, role: str | None) -> BalanceResult:
    """Return the result as the no-result reason of a balance refusal of the same name."""
    reason = refusal.reason
    if isinstance(reason, RefusalReason):
        outcome = _REFUSAL_OUTCOME[reason]
    else:
        outcome = _REFUSAL_OUTCOME.get(reason, Outcome.INCOMPATIBLE)
    return replace(
        result,
        outcome=outcome,
        reason=reason,
        role=refusal.solution or (refusal.sources[0] if refusal.sources else role),
        time_hours=refusal.time_hours,
        segment_start_hours=refusal.segment_start_hours,
        segment_end_hours=refusal.segment_end_hours,
        species=(
            refusal.species
            if refusal.reason
            in {
                RefusalReason.OPENING_AMOUNT_MISSING,
                RefusalReason.INOCULATION_EVENT_MISSING,
                RefusalReason.DELIVERED_TWICE,
            }
            else None
        ),
        inoculation_event_count=refusal.inoculation_event_count,
        sources=refusal.sources,
        solution=refusal.solution,
        size_g=refusal.size_g,
    )


def refused_run_fact(result: BalanceResult, refusal: RunFactRefusal) -> BalanceResult:
    """Project a refusal and its run-specific evidence into the result."""
    return replace(
        result,
        outcome=_REFUSAL_OUTCOME.get(refusal.reason, Outcome.INCOMPATIBLE),
        reason=refusal.reason,
        role=refusal.role,
        time_hours=refusal.time_hours,
        sources=refusal.sources,
        message=refusal.message,
    )
