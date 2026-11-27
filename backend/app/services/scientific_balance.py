"""Evaluate balance quantities of an open reactor from one resolved input per role.

The arithmetic is ``reactor_balance``'s and the growth fit is ``rate:v1``'s. This module
sorts every input's observations into the evaluator's buckets, hands the included ones to
the balance and turns its refusals into no-result reasons of the same name
(``docs/contracts/scientific-specifications.md``, "Balance quantities on several inputs").
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, get_args
from uuid import UUID

from app.core.quality import classify_reading
from app.schemas.scientific_specs import (
    SPECIES_ROLES,
    AllWindow,
    BalanceMethodName,
    BalanceRole,
    IntervalWindow,
    ScientificSpecV2,
)
from app.services.reactor_balance import (
    Channel,
    Refusal,
    RefusalReason,
    corrected_log_amounts,
    species_balance,
    species_yield,
)
from app.services.reactor_record import MeasuredVolume, ReactorRecord, Series, VolumeReading
from app.services.scientific_methods import (
    EVALUATOR_VERSION,
    IMPLEMENTATION_DIGEST,
    REASON_OUTCOME,
    UNIT_REASONS,
    ObservationAccounting,
    Outcome,
    RateFit,
    RateFitEvidence,
    RateObservationAccounting,
    ReasonCode,
    ResolvedAcquisition,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
    input_context_reason,
)

IntervalCovers = Literal["scatter_about_fit"]
IntervalWithheld = Literal["not_propagated_through_balance"]
_Points = list[tuple[float, float]]
_ROLES: tuple[BalanceRole, ...] = get_args(BalanceRole)

_REFUSAL_OUTCOME: Mapping[RefusalReason, Outcome] = {
    RefusalReason.NO_VOLUME_CHANNEL: Outcome.MISSING,
    RefusalReason.NO_ONLINE_BRACKET: Outcome.MISSING,
    RefusalReason.BRACKET_TOO_WIDE: Outcome.MISSING,
    RefusalReason.INSUFFICIENT_OBSERVATIONS: Outcome.MISSING,
    RefusalReason.NO_SHARED_INTERVAL: Outcome.MISSING,
    RefusalReason.NON_POSITIVE_AMOUNT: Outcome.MISSING,
    RefusalReason.NON_POSITIVE_CONSUMPTION: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_VOLUME: Outcome.INCOMPATIBLE,
    RefusalReason.DECREASING_COUNTER: Outcome.INCOMPATIBLE,
    RefusalReason.REPEATED_TIME: Outcome.AMBIGUOUS,
}


@dataclass(frozen=True, slots=True)
class BalanceResult:
    """The outcome of one balance method on one run.

    ``accounting`` holds every input's buckets, in role order. ``role`` and ``time_hours``
    are the input and time that decided a non-value, when known; a segment wider than the
    cap has the readings that bound it, ``segment_start_hours`` and ``segment_end_hours``,
    in place of a time. ``actual_start_hours`` and ``actual_end_hours`` are the first and
    last observation the value spans. A growth rate's ``fit`` has the slope's standard
    error, whose interval covers only the scatter of the corrected log amounts about the
    fit, not volume or assay error (``interval_covers``); net formation and yield have no
    interval and say why in ``interval_withheld``.
    """

    run_id: UUID
    method: BalanceMethodName
    outcome: Outcome
    accounting: Mapping[BalanceRole, ObservationAccounting]
    value: float | None = None
    reason: ReasonCode | RefusalReason | None = None
    role: BalanceRole | None = None
    time_hours: float | None = None
    segment_start_hours: float | None = None
    segment_end_hours: float | None = None
    actual_start_hours: float | None = None
    actual_end_hours: float | None = None
    fit: RateFitEvidence | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None
    evaluator_version: int = EVALUATOR_VERSION
    implementation_digest: str = IMPLEMENTATION_DIGEST


@dataclass(frozen=True, slots=True)
class _Reduced:
    outcome: Outcome
    value: float | None
    start_hours: float | None
    end_hours: float | None
    reason: ReasonCode | None = None
    fit: RateFitEvidence | None = None


def _net_formation(
    record: ReactorRecord, start: float, end: float, gap: float
) -> _Reduced | Refusal:
    balance = species_balance(record, "concentration", start, end, max_bracket_gap_hours=gap)
    if isinstance(balance, Refusal):
        return balance
    return _Reduced(Outcome.VALUE, balance.net_formation_g, balance.start_hours, balance.end_hours)


def _yield(record: ReactorRecord, start: float, end: float, gap: float) -> _Reduced | Refusal:
    result = species_yield(
        record,
        formed="formed_concentration",
        consumed="consumed_concentration",
        start_hours=start,
        end_hours=end,
        max_bracket_gap_hours=gap,
    )
    if isinstance(result, Refusal):
        return result
    span = result.formed
    return _Reduced(Outcome.VALUE, result.value_g_per_g, span.start_hours, span.end_hours)


def _growth(record: ReactorRecord, start: float, end: float, gap: float) -> _Reduced | Refusal:
    corrected = corrected_log_amounts(
        record, "concentration", start, end, max_bracket_gap_hours=gap
    )
    if isinstance(corrected, Refusal):
        return corrected
    fit = RateFit(logarithmic=False)
    for time, value in zip(corrected.times_hours, corrected.values, strict=True):
        fit.add(time, value)
    reduced = fit.finish()
    return _Reduced(reduced.outcome, reduced.value, fit.start, fit.end, reduced.reason, reduced.fit)


@dataclass(frozen=True, slots=True)
class BalanceMethodDefinition:
    """A balance method's version, its reduction and what its uncertainty covers.

    ``logged_role`` is the input whose observations that are not positive are left out of
    a log and counted as ``nonpositive``.
    """

    version: int
    reduce: Callable[[ReactorRecord, float, float, float], _Reduced | Refusal]
    logged_role: BalanceRole | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None


BALANCE_METHODS: Mapping[BalanceMethodName, BalanceMethodDefinition] = {
    "net_formation:v1": BalanceMethodDefinition(
        1, _net_formation, interval_withheld="not_propagated_through_balance"
    ),
    "yield:v1": BalanceMethodDefinition(
        1, _yield, interval_withheld="not_propagated_through_balance"
    ),
    "growth_rate_on_amounts:v1": BalanceMethodDefinition(
        1, _growth, logged_role="concentration", interval_covers="scatter_about_fit"
    ),
}


def _context_reason(
    spec: ScientificSpecV2, role: BalanceRole, run_input: RunEvaluationInput
) -> ReasonCode | None:
    unit = run_input.values_unit_id
    if unit is None:
        raise ValueError(f"{role} values are in the role's basis, never dimensionless")
    if isinstance(unit, Unresolved):
        if unit.reason not in UNIT_REASONS:
            raise ValueError(f"{unit.reason} is not a reason for values_unit_id")
        return unit.reason
    return input_context_reason(spec.inputs[role], spec.selection.window, run_input)


def _bounds(spec: ScientificSpecV2, inputs: Sequence[RunEvaluationInput]) -> tuple[float, float]:
    window = spec.selection.window
    if isinstance(window, AllWindow):
        return -math.inf, math.inf
    if isinstance(window, IntervalWindow):
        return window.start_hours, window.end_hours
    instances = {run_input.window_instance for run_input in inputs}
    if len(instances) != 1:
        raise ValueError("every input of one run carries the same phase instance")
    (instance,) = instances
    assert isinstance(instance, ResolvedInterval), "checked by input_context_reason"
    return instance.start_hours, instance.end_hours


def _classify(
    run_input: RunEvaluationInput,
    quality: frozenset[str],
    bounds: tuple[float, float],
    *,
    online: bool,
    logged: bool,
) -> tuple[ObservationAccounting, _Points]:
    """Bucket one input's observations and return the points the balance reads.

    An online input keeps the readings that bracket the window's bounds as well as those
    inside it. A logged input's points include those that are not positive, so the balance
    can tell too few observations from too few positive ones.
    """
    acquisition = run_input.acquisition
    assert isinstance(acquisition, ResolvedAcquisition), "checked by input_context_reason"
    counts = dict.fromkeys(RateObservationAccounting.__dataclass_fields__, 0)
    timed: _Points = []
    for observation in run_input.observations:
        if observation.acquisition_id != acquisition.acquisition_id:
            raise ValueError(
                f"observation {observation.origin_id} belongs to acquisition "
                f"{observation.acquisition_id}, not the resolved {acquisition.acquisition_id}"
            )
        value, time = observation.value, observation.time_hours
        if observation.quality not in quality:
            counts["quality_excluded"] += 1
        elif value is None or classify_reading(value) == "missing":
            counts["missing_value"] += 1
        elif time is None:
            counts["untimed"] += 1
        else:
            timed.append((time, value))
    low, high = bounds
    if online:
        low = max((time for time, _ in timed if time <= low), default=low)
        high = min((time for time, _ in timed if time >= high), default=high)
    points: _Points = []
    for time, value in timed:
        if not low <= time <= high:
            counts["outside_window"] += 1
        elif math.isinf(value):
            counts["non_finite"] += 1
        else:
            counts["nonpositive" if logged and value <= 0 else "included"] += 1
            points.append((time, value))
    if logged:
        return RateObservationAccounting(**counts), points
    del counts["nonpositive"]
    return ObservationAccounting(**counts), points


def _series(points: _Points) -> Series:
    ordered = sorted(points, key=lambda point: point[0])
    return Series([time for time, _ in ordered], [value for _, value in ordered])


def _record(points: Mapping[BalanceRole, _Points]) -> ReactorRecord:
    sampled = points.get("sampled_volume")
    return ReactorRecord(
        volume=MeasuredVolume(_series(points["volume"]), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={
            role: _series(points[role]) for role in SPECIES_ROLES if role in points
        },
        sampled_volume_l=None if sampled is None else _series(sampled),
        delivered_g={
            role: _series(points[delivered])
            for role, delivered in SPECIES_ROLES.items()
            if delivered in points
        },
    )


def _refusal_role(refusal: Refusal) -> BalanceRole | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    species = next((role for role in SPECIES_ROLES if role == refusal.species), None)
    if species is not None and refusal.channel is Channel.DELIVERED:
        return SPECIES_ROLES[species]
    return species


def evaluate_balance(
    spec: ScientificSpecV2, inputs: Mapping[BalanceRole, RunEvaluationInput]
) -> BalanceResult:
    """Evaluate one run's balance quantity from one resolved input per role.

    The inputs must already be on one clock: the balance places online readings at
    observation times, and nothing here checks a source or an origin. Each input's values
    are in its role's basis (g/L, g or L), which the caller converted to. Every input's
    observations land in the evaluator's buckets in their order; an online reading outside
    the readings that bracket the window is ``outside_window``. A balance refusal is a
    no-result reason of the same name, with the role and the time or segment that decided it.

    Raises:
        ValueError: the inputs contradict the spec or each other: roles other than the
            spec's, inputs of different runs or phase instances, dimensionless values, an
            observation from another acquisition, or a reason in the wrong slot.
    """
    if inputs.keys() != spec.inputs.keys():
        raise ValueError("the inputs are exactly the spec's roles")
    roles = [role for role in _ROLES if role in inputs]
    run_ids = {inputs[role].run_id for role in roles}
    if len(run_ids) != 1:
        raise ValueError("every input belongs to one run")
    method = spec.calculation.method
    definition = BALANCE_METHODS[method]
    result = BalanceResult(
        run_id=run_ids.pop(),
        method=method,
        outcome=Outcome.MISSING,
        accounting={
            role: RateObservationAccounting()
            if role == definition.logged_role
            else ObservationAccounting()
            for role in roles
        },
        interval_covers=definition.interval_covers,
        interval_withheld=definition.interval_withheld,
    )
    for role in roles:
        reason = _context_reason(spec, role, inputs[role])
        if reason is not None:
            return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=role)

    bounds = _bounds(spec, [inputs[role] for role in roles])
    quality = frozenset(spec.selection.quality)
    accounting: dict[BalanceRole, ObservationAccounting] = {}
    points: dict[BalanceRole, _Points] = {}
    for role in roles:
        accounting[role], points[role] = _classify(
            inputs[role],
            quality,
            bounds,
            online=role not in SPECIES_ROLES,
            logged=role == definition.logged_role,
        )
    result = replace(result, accounting=accounting)
    non_finite = next((role for role in roles if accounting[role].non_finite), None)
    if non_finite is not None:
        reason = ReasonCode.NON_FINITE_VALUE
        return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=non_finite)

    reduced = definition.reduce(
        _record(points), *bounds, spec.calculation.parameters.max_bracket_gap_hours
    )
    if isinstance(reduced, Refusal):
        return replace(
            result,
            outcome=_REFUSAL_OUTCOME[reduced.reason],
            reason=reduced.reason,
            role=_refusal_role(reduced),
            time_hours=reduced.time_hours,
            segment_start_hours=reduced.segment_start_hours,
            segment_end_hours=reduced.segment_end_hours,
        )
    return replace(
        result,
        outcome=reduced.outcome,
        value=reduced.value,
        reason=reduced.reason,
        actual_start_hours=reduced.start_hours,
        actual_end_hours=reduced.end_hours,
        fit=reduced.fit,
    )
