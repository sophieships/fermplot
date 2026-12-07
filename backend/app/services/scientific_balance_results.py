"""Evidence and refusal outcomes for version 2 reactor balance methods."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Literal
from uuid import UUID

from app.schemas.balance_specs import BalanceMethod
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.reactor_balance_results import RebuiltVolumeCorrection
from app.services.reactor_elements import ElementClosure
from app.services.reactor_gas_record import GasTotals
from app.services.reactor_mass import MassClosure
from app.services.reactor_refusals import Refusal, RefusalReason
from app.services.scientific_methods import (
    EVALUATOR_VERSION,
    IMPLEMENTATION_DIGEST,
    ObservationAccounting,
    Outcome,
    RateFitEvidence,
    ReasonCode,
)

IntervalCovers = Literal["scatter_about_fit"]
IntervalWithheld = Literal["not_propagated_through_balance"]
NO_CALIBRATIONS: Mapping[UUID, RunCalibrationRead] = MappingProxyType({})


class BalanceReason(StrEnum):
    """A no-result reason of a balance quantity that no balance refusal gives."""

    PARTIAL_COVERAGE = "partial_coverage"
    CALIBRATION_MISSING = "calibration_missing"


_REFUSAL_OUTCOME: Mapping[RefusalReason, Outcome] = {
    RefusalReason.NO_VOLUME_CHANNEL: Outcome.MISSING,
    RefusalReason.NO_ONLINE_BRACKET: Outcome.MISSING,
    RefusalReason.BRACKET_TOO_WIDE: Outcome.MISSING,
    RefusalReason.INSUFFICIENT_OBSERVATIONS: Outcome.MISSING,
    RefusalReason.NO_SHARED_INTERVAL: Outcome.MISSING,
    RefusalReason.INOCULATION_EVENT_MISSING: Outcome.MISSING,
    RefusalReason.OPENING_AMOUNT_MISSING: Outcome.MISSING,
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
    RefusalReason.REPEATED_TIME: Outcome.AMBIGUOUS,
}


@dataclass(frozen=True, slots=True)
class BalanceReduction:
    """One method's reduced value and evidence before input accounting is attached."""

    outcome: Outcome
    value: float | None
    start_hours: float | None
    end_hours: float | None
    reason: ReasonCode | None = None
    fit: RateFitEvidence | None = None
    opening_amount: OpeningAmountEvidence | None = None
    volume_correction: RebuiltVolumeCorrection | None = None
    volume_warning: str | None = None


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
    error (``interval_covers``); net formation, yield and closure have no interval and say
    why in ``interval_withheld``. ``closure`` and ``mass_closure`` hold the counted terms, and
    a partial one is ``partial_coverage`` with no value; ``gas`` holds the totals its gas
    form gave. ``calibrations`` holds each calibration used, by optical density input key.
    """

    run_id: UUID
    method: BalanceMethod
    outcome: Outcome
    accounting: Mapping[str, ObservationAccounting]
    value: float | None = None
    reason: ReasonCode | RefusalReason | BalanceReason | None = None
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


def refused(result: BalanceResult, refusal: Refusal, role: str | None) -> BalanceResult:
    """Return the result as the no-result reason of a balance refusal of the same name."""
    return replace(
        result,
        outcome=_REFUSAL_OUTCOME[refusal.reason],
        reason=refusal.reason,
        role=role,
        time_hours=refusal.time_hours,
        segment_start_hours=refusal.segment_start_hours,
        segment_end_hours=refusal.segment_end_hours,
        species=(
            refusal.species
            if refusal.reason
            in {RefusalReason.OPENING_AMOUNT_MISSING, RefusalReason.INOCULATION_EVENT_MISSING}
            else None
        ),
        inoculation_event_count=refusal.inoculation_event_count,
    )
