"""Evaluate balance quantities of an open reactor from one resolved input per role.

The arithmetic is ``reactor_balance``'s and the growth fit is ``rate:v1``'s. This module
sorts every input's observations into the evaluator's buckets, hands the included ones to
the balance and turns its refusals into no-result reasons of the same name
(``docs/contracts/scientific-specifications.md``, "Balance quantities on several inputs").
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Literal
from uuid import UUID

from app.core.quality import classify_reading
from app.schemas.balance_specs import (
    OPTICAL_DENSITY_ROLES,
    SPECIES_ROLES,
    BalanceMethodName,
    BalanceRole,
    ClosureMethodName,
    ScientificSpecV2,
    entry_key,
    optical_density_keys,
    spec_inputs,
)
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.scientific_specs import AllWindow, IntervalWindow, SpecInput, Window
from app.services.reactor_balance import (
    Channel,
    Refusal,
    RefusalReason,
    corrected_log_amounts,
    species_balance,
    species_yield,
)
from app.services.reactor_elements import ElementClosure
from app.services.reactor_gas import GasTotals
from app.services.reactor_inputs import biomass_from_optical_density, optical_density_stand_downs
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
    RefusalReason.NON_POSITIVE_AMOUNT: Outcome.MISSING,
    RefusalReason.NO_OFFLINE_BRACKET: Outcome.MISSING,
    RefusalReason.GAS_BASIS_UNRESOLVED: Outcome.MISSING,
    RefusalReason.NON_POSITIVE_CONSUMPTION: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_VOLUME: Outcome.INCOMPATIBLE,
    RefusalReason.DECREASING_COUNTER: Outcome.INCOMPATIBLE,
    RefusalReason.GASSED_LEVEL: Outcome.INCOMPATIBLE,
    RefusalReason.OUT_OF_RANGE: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_OUTLET_INERT: Outcome.INCOMPATIBLE,
    RefusalReason.NON_POSITIVE_INPUT: Outcome.INCOMPATIBLE,
    RefusalReason.REPEATED_TIME: Outcome.AMBIGUOUS,
}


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
    why in ``interval_withheld``. A closure's ``closure`` holds every term it counted, and
    a partial one is ``partial_coverage`` with no value; ``gas`` holds the totals its gas
    form gave. ``calibrations`` holds each calibration used, by optical density input key.
    """

    run_id: UUID
    method: BalanceMethodName | ClosureMethodName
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
    gas: GasTotals | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None
    evaluator_version: int = EVALUATOR_VERSION
    implementation_digest: str = IMPLEMENTATION_DIGEST
    calibrations: Mapping[str, RunCalibrationRead] = MappingProxyType({})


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
    spec_input: SpecInput, window: Window, key: str, run_input: RunEvaluationInput
) -> ReasonCode | None:
    unit = run_input.values_unit_id
    if unit is None:
        raise ValueError(f"{key} values are in the input's basis, never dimensionless")
    if isinstance(unit, Unresolved):
        if unit.reason not in UNIT_REASONS:
            raise ValueError(f"{unit.reason} is not a reason for values_unit_id")
        return unit.reason
    return input_context_reason(spec_input, window, run_input)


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


@dataclass(frozen=True, slots=True)
class Admitted:
    """Every input's included readings as a series, on the bounds the window gives."""

    result: BalanceResult
    series: Mapping[str, Series]
    bounds: tuple[float, float]


def one_run(spec: ScientificSpecV2, inputs: Mapping[str, RunEvaluationInput]) -> UUID:
    """Return the run every input belongs to.

    Raises:
        ValueError: the inputs are not exactly the spec's, or belong to several runs.
    """
    if inputs.keys() != spec_inputs(spec).keys():
        raise ValueError("the inputs are exactly the spec's roles and entry inputs")
    run_ids = {run_input.run_id for run_input in inputs.values()}
    if len(run_ids) != 1:
        raise ValueError("every input belongs to one run")
    return run_ids.pop()


def admit_inputs(
    result: BalanceResult,
    spec: ScientificSpecV2,
    inputs: Mapping[str, RunEvaluationInput],
    *,
    offline: Collection[str],
    calibrations: Mapping[UUID, RunCalibrationRead] = NO_CALIBRATIONS,
    logged: str | None = None,
) -> BalanceResult | Admitted:
    """Bucket every input's observations and return the readings the balance reads.

    ``result`` is the method's empty result on the run of ``one_run``. An input whose unit,
    acquisition or phase did not resolve returns it with that reason and input, and no
    input's observations read; a non-finite reading returns it with every input's buckets.
    A read optical density input needs a calibration before context is checked. Its
    included readings become broth concentrations. Skipped inputs keep empty buckets.
    Every input but an ``offline`` one keeps the readings that bracket the window.

    Raises:
        ValueError: an input's values are dimensionless, its unit holds a reason of
            another slot, an observation is from another acquisition, or the inputs carry
            different phase instances.
    """
    specified = spec_inputs(spec)
    result = replace(
        result,
        accounting={
            key: RateObservationAccounting() if key == logged else ObservationAccounting()
            for key in specified
        },
    )
    pairs = optical_density_keys(spec)
    down = optical_density_stand_downs(pairs, inputs)
    active = {key: given for key, given in specified.items() if key not in down}
    used: dict[str, RunCalibrationRead] = {}
    for key in pairs:
        if key in active:
            calibration = calibrations.get(specified[key].metric_id)
            if calibration is None:
                return replace(
                    result,
                    outcome=Outcome.MISSING,
                    reason=BalanceReason.CALIBRATION_MISSING,
                    role=key,
                )
            used[key] = calibration
    for key, spec_input in active.items():
        reason = _context_reason(spec_input, spec.selection.window, key, inputs[key])
        if reason is not None:
            return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=key)

    bounds = _bounds(spec, [inputs[key] for key in active])
    quality = frozenset(spec.selection.quality)
    accounting = dict(result.accounting)
    series: dict[str, Series] = {}
    unassayed_delivery = {
        entry_key(index, "delivered")
        for index, entry in enumerate(spec.species)
        if entry.sort == "unassayed" and "delivered" in entry.inputs
    }
    for key in active:
        observation_bounds = (-math.inf, bounds[1]) if key in unassayed_delivery else bounds
        accounting[key], points = _classify(
            inputs[key],
            quality,
            observation_bounds,
            online=key not in offline,
            logged=key == logged,
        )
        if key in used:
            points = biomass_from_optical_density(points, used[key])
        series[pairs.get(key, key)] = _series(points)
    result = replace(result, accounting=accounting, calibrations=used)
    non_finite = next((key for key in specified if accounting[key].non_finite), None)
    if non_finite is not None:
        reason = ReasonCode.NON_FINITE_VALUE
        return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=non_finite)
    return Admitted(result, series, bounds)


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
    )


def _record(series: Mapping[str, Series]) -> ReactorRecord:
    return ReactorRecord(
        volume=MeasuredVolume(series["volume"], VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={role: series[role] for role in SPECIES_ROLES if role in series},
        sampled_volume_l=series.get("sampled_volume"),
        delivered_g={
            role: series[delivered]
            for role, delivered in SPECIES_ROLES.items()
            if delivered in series
        },
    )


def _refusal_role(refusal: Refusal, result: BalanceResult) -> BalanceRole | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    species = next((role for role in SPECIES_ROLES if role == refusal.species), None)
    if species is not None and refusal.channel is Channel.DELIVERED:
        return SPECIES_ROLES[species]
    if species == "formed_concentration" and "formed_optical_density" in result.calibrations:
        return "formed_optical_density"
    return species


def evaluate_balance(
    spec: ScientificSpecV2,
    inputs: Mapping[BalanceRole, RunEvaluationInput],
    *,
    calibrations: Mapping[UUID, RunCalibrationRead] = NO_CALIBRATIONS,
) -> BalanceResult:
    """Evaluate one run's balance quantity from one resolved input per role.

    The inputs must already be on one clock: the balance places online readings at
    observation times, and nothing here checks a source or an origin. Each input's values
    are in its role's basis (g/L, g or L), which the caller converted to. Optical density
    values are in the metric's canonical unit. Every input's
    observations land in the evaluator's buckets in their order; an online reading outside
    the readings that bracket the window is ``outside_window``. A balance refusal is a
    no-result reason of the same name, with the role and the time or segment that decided it.
    A closure is ``scientific_closure.evaluate_closure``'s.

    Raises:
        ValueError: the spec is a closure, or the inputs contradict the spec or each other:
            roles other than the spec's, inputs of different runs or phase instances,
            dimensionless values, an observation from another acquisition, or a reason in
            the wrong slot.
    """
    method = spec.calculation.method
    if method == "closure:v1":
        raise ValueError("a closure is evaluated by evaluate_closure")
    definition = BALANCE_METHODS[method]
    keyed: dict[str, RunEvaluationInput] = {role: given for role, given in inputs.items()}
    empty = BalanceResult(
        run_id=one_run(spec, keyed),
        method=method,
        outcome=Outcome.MISSING,
        accounting={},
        interval_covers=definition.interval_covers,
        interval_withheld=definition.interval_withheld,
    )
    admitted = admit_inputs(
        empty,
        spec,
        keyed,
        offline=SPECIES_ROLES.keys() | OPTICAL_DENSITY_ROLES.keys(),
        calibrations=calibrations,
        logged=definition.logged_role,
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    gap = spec.calculation.parameters.max_bracket_gap_hours
    reduced = definition.reduce(_record(admitted.series), *admitted.bounds, gap)
    if isinstance(reduced, Refusal):
        return refused(admitted.result, reduced, _refusal_role(reduced, admitted.result))
    return replace(
        admitted.result,
        outcome=reduced.outcome,
        value=reduced.value,
        reason=reduced.reason,
        actual_start_hours=reduced.start_hours,
        actual_end_hours=reduced.end_hours,
        fit=reduced.fit,
    )
