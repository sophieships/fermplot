"""Admit resolved inputs for reactor balances and closures."""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from math import isinf
from uuid import UUID

from app.core.analysis_balance_choices import REPEAT_ADVISORY_THRESHOLD
from app.core.quality import classify_reading
from app.schemas.balance_specs import ScientificSpecV2, entry_key, optical_density_keys, spec_inputs
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.scientific_specs import AllWindow, IntervalWindow, SpecInput, Window
from app.services.balance.evaluator.repeats import (
    AdmittedReading,
    BalanceEvaluationInput,
    RepeatDisagreement,
    RepeatGroup,
    reduce_assay_repeats,
)
from app.services.balance.evaluator.results import (
    NO_CALIBRATIONS,
    BalanceInputAccounting,
    BalanceReason,
    BalanceResult,
    CensoredAssay,
    refused,
)
from app.services.balance.kernel import Refusal, RefusalReason, Series
from app.services.scientific_methods import (
    REASON_OUTCOME,
    UNIT_REASONS,
    Observation,
    Outcome,
    ReasonCode,
    ResolvedAcquisition,
    ResolvedInterval,
    RunEvaluationInput,
    Unread,
    Unresolved,
    input_context_reason,
)

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BalanceWindow:
    bounds: tuple[float, float]
    production_phase: bool
    opening: float | None
    unassayed: frozenset[str]

    def for_role(self, key: str) -> tuple[float, float]:
        if key in self.unassayed:
            return -math.inf, self.bounds[1]
        if self.production_phase and key == "sampled_volume" and self.opening is not None:
            return self.opening, self.bounds[1]
        return self.bounds


def balance_window(
    spec: ScientificSpecV2,
    bounds: tuple[float, float],
    opening: float | None,
    closing: float | None,
    final_harvest: float | None,
) -> BalanceWindow:
    """Use the same physical interval for admission and for checking missing timestamps."""
    production = closing is not None and spec.selection.window.kind == "event_span"
    low, high = bounds
    if closing is not None:
        high = closing
    if final_harvest is not None:
        high = min(high, final_harvest)
    if opening is not None and not production:
        low = min(opening, high)
    unassayed = frozenset(
        entry_key(index, "delivered")
        for index, entry in enumerate(spec.species)
        if entry.sort == "unassayed" and "delivered" in entry.inputs
    )
    return BalanceWindow((low, high), production, opening, unassayed)


def _boundary_limit(
    readings: Sequence[AdmittedReading],
    limits: Sequence[Observation],
    start: float,
    bracket_start: bool,
) -> Observation | None:
    """Find a limit that would move an endpoint or change the opening interpolation."""
    if not limits:
        return None
    measured = {t for t, _, _ in readings}
    missing = {
        o.time_hours: o for o in limits if o.time_hours is not None and o.time_hours not in measured
    }
    if not missing:
        return None
    times = measured | missing.keys()
    closing = max(times)
    if closing in missing:
        return missing[closing]
    if not bracket_start:
        return missing.get(min(times))
    if start in measured:
        return None
    left = max((t for t in times if t <= start), default=start)
    right = min((t for t in times if t >= start), default=start)
    return missing.get(left) or missing.get(right)


def classify_balance_observations(
    run_input: RunEvaluationInput,
    quality: frozenset[str],
    bounds: tuple[float, float],
    *,
    online: bool,
    logged: bool,
    allow_left_censored: bool,
    bracket_start: bool = False,
    endpoint_limits: list[Observation] | None = None,
) -> tuple[BalanceInputAccounting, list[AdmittedReading], tuple[CensoredAssay, ...]]:
    """Bucket one input's observations and keep the provenance of admitted readings.

    An online input keeps the readings that bracket the window's bounds as well as those
    inside it. A logged input's points include those that are not positive, so the balance
    can tell too few observations from too few positive ones.
    """
    acquisition = run_input.acquisition
    assert isinstance(acquisition, ResolvedAcquisition), "checked by input_context_reason"
    counts = dict.fromkeys(BalanceInputAccounting.__dataclass_fields__, 0)
    timed: list[AdmittedReading] = []
    prior_limits: list[float] = []
    for observation in run_input.observations:
        if observation.acquisition_id != acquisition.acquisition_id:
            raise ValueError(
                f"observation {observation.origin_id} belongs to acquisition "
                f"{observation.acquisition_id}, not the resolved {acquisition.acquisition_id}"
            )
        value, time = observation.value, observation.time_hours
        if observation.quality not in quality:
            counts["quality_excluded"] += 1
        elif (
            isinstance(observation, Unread)
            or observation.censoring is not None
            and (not allow_left_censored or observation.censoring != "left")
        ):
            if time is not None:
                if time > bounds[1] or (time < bounds[0] and not bracket_start):
                    counts["outside_window"] += 1
                    continue
                if endpoint_limits is not None:
                    endpoint_limits.append(observation)
                if time < bounds[0]:
                    prior_limits.append(time)
                    continue
            counts["missing_value"] += 1
        elif value is None or classify_reading(value) == "missing":
            outside = time is not None and not bounds[0] <= time <= bounds[1]
            counts["outside_window" if outside else "missing_value"] += 1
        elif time is None:
            counts["untimed"] += 1
        else:
            timed.append((time, value, observation))
    low, high = bounds
    if online or bracket_start:
        low = max((time for time, _, _ in timed if time <= low), default=-math.inf)
    for time in prior_limits:
        counts["outside_window" if time < low else "missing_value"] += 1
    if online:
        high = min((time for time, _, _ in timed if time >= high), default=high)
    readings: list[AdmittedReading] = []
    censored = []
    for time, value, observation in timed:
        if not low <= time <= high:
            counts["outside_window"] += 1
        elif isinf(value):
            counts["non_finite"] += 1
        elif observation.censoring is not None:
            assay = CensoredAssay(observation.origin_id, time, value)
            if value <= 0:
                _logger.warning(
                    "Assay %s reporting limit must be positive, got %g g/L",
                    assay.assay_origin,
                    value,
                )
                counts["missing_value"] += 1
                continue
            censored.append(assay)
            counts["included"] += 1
            readings.append((time, 0.0, observation))
        else:
            counts["nonpositive" if logged and value <= 0 else "included"] += 1
            readings.append((time, value, observation))
    return BalanceInputAccounting(**counts), readings, tuple(censored)


def optical_density_stand_downs(
    pairs: Mapping[str, str], inputs: Mapping[str, RunEvaluationInput]
) -> frozenset[str]:
    """Choose which named inputs to skip, preferring a dry weight acquisition."""
    skipped: set[str] = set()
    for optical_density, concentration in pairs.items():
        if optical_density in inputs and concentration in inputs:
            acquisition = inputs[concentration].acquisition
            if (
                isinstance(acquisition, Unresolved)
                and acquisition.reason is ReasonCode.ACQUISITION_NONE_ELIGIBLE
            ):
                skipped.add(concentration)
            else:
                skipped.add(optical_density)
    return frozenset(skipped)


def biomass_from_optical_density(
    points: Sequence[tuple[float, float]], calibration: RunCalibrationRead
) -> list[tuple[float, float]]:
    """Convert optical density to grams of dry weight per liter of broth."""
    return [(time, value * calibration.g_per_l_per_unit) for time, value in points]


def _context_reason(
    spec_input: SpecInput,
    window: Window,
    key: str,
    run_input: RunEvaluationInput,
    *,
    allows_dimensionless: bool,
) -> ReasonCode | None:
    unit = run_input.values_unit_id
    if unit is None and not allows_dimensionless:
        raise ValueError(f"{key} values are in the input's basis, never dimensionless")
    if isinstance(unit, Unresolved) and unit.reason not in UNIT_REASONS:
        raise ValueError(f"{unit.reason} is not a reason for values_unit_id")
    if isinstance(run_input, BalanceEvaluationInput) and run_input.resolver_reason is not None:
        return run_input.resolver_reason
    context = input_context_reason(spec_input, window, run_input)
    return unit.reason if isinstance(unit, Unresolved) else context


def _bounds(
    spec: ScientificSpecV2,
    inputs: Sequence[RunEvaluationInput],
    run_window: ResolvedInterval | None,
) -> tuple[float, float]:
    window = spec.selection.window
    if isinstance(window, AllWindow):
        return -math.inf, math.inf
    if isinstance(window, IntervalWindow):
        return window.start_hours, window.end_hours
    instances = {run_input.window_instance for run_input in inputs}
    if run_window is not None:
        instances.add(run_window)
    if len(instances) != 1:
        raise ValueError("every input of one run carries the same phase instance")
    (instance,) = instances
    assert isinstance(instance, ResolvedInterval), "checked by input_context_reason"
    return instance.start_hours, instance.end_hours


@dataclass(frozen=True, slots=True)
class Admitted:
    """The balance's input series and the bounds of its selected window."""

    result: BalanceResult
    series: Mapping[str, Series]
    bounds: tuple[float, float]
    censored_assays: tuple[CensoredAssay, ...]
    assay_origins: Mapping[str, Mapping[float, str]]


def one_run(
    spec: ScientificSpecV2, inputs: Mapping[str, RunEvaluationInput], *, run_id: UUID | None = None
) -> UUID:
    """Return the run every input belongs to.

    Raises:
        ValueError: the inputs are not exactly the spec's, or belong to several runs.
    """
    if inputs.keys() != spec_inputs(spec).keys():
        raise ValueError("the inputs are exactly the spec's roles and entry inputs")
    run_ids = {run_input.run_id for run_input in inputs.values()}
    if run_id is not None:
        run_ids.add(run_id)
    if len(run_ids) != 1:
        raise ValueError("every input belongs to one run")
    return run_ids.pop()


def admit_inputs(
    result: BalanceResult,
    spec: ScientificSpecV2,
    inputs: Mapping[str, RunEvaluationInput],
    *,
    offline: Collection[str],
    unused: Collection[str] = (),
    dimensionless: Collection[str] = (),
    calibrations: Mapping[UUID, RunCalibrationRead] = NO_CALIBRATIONS,
    logged: str | None = None,
    opening_hours: float | None = None,
    closing_hours: float | None = None,
    final_harvest_hours: float | None = None,
    censored_role: str | None = None,
    run_window: ResolvedInterval | None = None,
) -> BalanceResult | Admitted:
    """Bucket every input's observations and return the readings the balance reads.

    ``result`` is the method's empty result on the run of ``one_run``. A contributing input
    with unresolved context returns it with that reason and role before bucketing.
    A contributing non-finite reading returns it with every input's buckets.
    Quantitative sample readings are pooled before the series is built. A group over
    its acceptance limit withholds the result with its readings and role.
    An ``unused`` input still supplies context for caller-error checks and buckets for
    a resolved acquisition. An optical density input being read needs a calibration
    before context is checked. Its included readings become broth concentrations.
    The alternate biomass input keeps empty buckets. Every input except an
    ``offline`` one keeps the readings that bracket the window.

    Raises:
        ValueError: a dimensioned input's values are dimensionless, its unit holds a
            reason of another slot, an observation is from another acquisition, or the
            inputs carry different phase instances.
    """
    specified = spec_inputs(spec)
    result = replace(
        result,
        accounting={key: BalanceInputAccounting() for key in specified},
        unread_inputs=tuple(specified),
    )
    pairs = optical_density_keys(spec)
    down = optical_density_stand_downs(pairs, inputs)
    active = {key: given for key, given in specified.items() if key not in down}
    used: dict[str, RunCalibrationRead] = {}
    for key in pairs:
        if key in active and key not in unused:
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
        reason = _context_reason(
            spec_input,
            spec.selection.window,
            key,
            inputs[key],
            allows_dimensionless=key in dimensionless,
        )
        if reason is not None and key not in unused:
            given = inputs[key]
            return replace(
                result,
                outcome=REASON_OUTCOME[reason],
                reason=reason,
                role=key,
                time_hours=given.resolver_time_hours
                if isinstance(given, BalanceEvaluationInput)
                else None,
            )

    window = balance_window(
        spec,
        _bounds(spec, [inputs[key] for key in active], run_window),
        opening_hours,
        closing_hours,
        final_harvest_hours,
    )
    bounds = window.bounds
    if bounds[0] > bounds[1]:
        return refused(result, Refusal(RefusalReason.NO_SHARED_INTERVAL), None)
    quality = frozenset(spec.selection.quality)
    accounting = dict(result.accounting)
    unread = set(specified)
    series: dict[str, Series] = {}
    assay_origins: dict[str, Mapping[float, str]] = {}
    repeat_groups: dict[str, tuple[RepeatGroup, ...]] = {}
    disagreements: dict[str, tuple[RepeatDisagreement, ...]] = {}
    censored_assays: tuple[CensoredAssay, ...] = ()
    for key in active:
        run_input = inputs[key]
        if key in unused and isinstance(run_input.acquisition, Unresolved):
            continue
        endpoint_limits: list[Observation] = []
        bracket_start = window.production_phase and key == "concentration"
        accounting[key], readings, censored = classify_balance_observations(
            run_input,
            quality,
            window.for_role(key),
            online=key not in offline,
            bracket_start=bracket_start,
            endpoint_limits=endpoint_limits
            if key in offline or active[key].source_kind == "assay_results"
            else None,
            logged=key == logged,
            allow_left_censored=key == censored_role and active[key].source_kind == "assay_results",
        )
        unread.remove(key)
        if key in unused:
            continue
        if limit := _boundary_limit(readings, endpoint_limits, bounds[0], bracket_start):
            sign = "<" if limit.censoring == "left" else ">"
            return replace(
                result,
                reason=limit.reason if isinstance(limit, Unread) else ReasonCode.RESULT_CENSORED,
                role=key,
                time_hours=limit.time_hours,
                message=f"No measured value at {limit.time_hours} h. Supply a measured endpoint."
                if isinstance(limit, Unread)
                else f"Reading {sign}{limit.value} g/L at {limit.time_hours} h",
                accounting=accounting,
                unread_inputs=tuple(k for k in specified if k in unread),
            )
        if active[key].source_kind == "assay_results":
            repeat_input = run_input if isinstance(run_input, BalanceEvaluationInput) else None
            reduced = reduce_assay_repeats(
                readings,
                limit=repeat_input.repeat_limit if repeat_input else None,
                advisory_threshold=(
                    repeat_input.repeat_advisory_threshold
                    if repeat_input
                    else REPEAT_ADVISORY_THRESHOLD
                ),
            )
            points = reduced.points
            assay_origins[key] = reduced.origins
            accounting[key] = replace(
                accounting[key],
                pooled_groups=len(reduced.groups),
                pooled_readings=sum(len(group.readings) for group in reduced.groups),
            )
            if accounting[key].pooled_groups:
                repeat_groups[key] = reduced.groups
            if reduced.disagreements:
                disagreements[key] = reduced.disagreements
        else:
            points = [(time, value) for time, value, _ in readings]
        if key in used:
            points = biomass_from_optical_density(points, used[key])
        series[pairs.get(key, key)] = Series.from_points(points)
        if censored:
            censored_assays = censored
    result = replace(
        result,
        accounting=accounting,
        unread_inputs=tuple(key for key in specified if key in unread),
        calibrations=used,
        repeat_groups=repeat_groups,
        repeat_disagreements=disagreements,
    )
    non_finite = next(
        (key for key in active if key not in unused and accounting[key].non_finite), None
    )
    if non_finite is not None:
        reason = ReasonCode.NON_FINITE_VALUE
        return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=non_finite)
    for key, groups in result.repeat_disagreements.items():
        if rejected := next((group for group in groups if group.withheld), None):
            return replace(
                result,
                outcome=Outcome.INCOMPATIBLE,
                reason=BalanceReason.REPEATS_DISAGREE,
                role=key,
                time_hours=rejected.time_hours,
            )
    return Admitted(result, series, bounds, censored_assays, assay_origins)
