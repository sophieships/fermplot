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
from functools import partial
from uuid import UUID

from app.schemas.balance_specs import (
    CONCENTRATION_ROLES,
    OPTICAL_DENSITY_ROLES,
    SPECIES_ROLES,
    BalanceMethodName,
    BalanceParameters,
    BalanceRole,
    ScientificSpecV2,
    SpecificRateCalculation,
    entry_key,
    optical_density_keys,
    spec_inputs,
)
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.scientific_specs import AllWindow, IntervalWindow, SpecInput, Window
from app.services.reactor_balance import corrected_log_amounts, species_balance, species_yield
from app.services.reactor_inputs import (
    Withdrawals,
    biomass_from_optical_density,
    classify_balance_observations,
    optical_density_stand_downs,
)
from app.services.reactor_record import (
    MeasuredVolume,
    OpeningContext,
    ReactorRecord,
    Series,
    VolumeReading,
)
from app.services.reactor_refusals import Channel, Refusal, RefusalReason
from app.services.scientific_balance_bounds import reduce_bounded
from app.services.scientific_balance_results import (
    NO_CALIBRATIONS,
    BalanceReason,
    BalanceReduction,
    BalanceResult,
    CensoredAssay,
    IntervalCovers,
    IntervalWithheld,
    refused,
)
from app.services.scientific_methods import (
    REASON_OUTCOME,
    UNIT_REASONS,
    ObservationAccounting,
    Outcome,
    RateFit,
    RateObservationAccounting,
    ReasonCode,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
    input_context_reason,
)
from app.services.scientific_specific_rates import reduce_specific_rate


def _net_formation(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    (species,) = record.concentrations_g_per_l
    balance = species_balance(
        record, species, start, end, max_bracket_gap_hours=parameters.max_bracket_gap_hours
    )
    if isinstance(balance, Refusal):
        return balance
    return BalanceReduction(
        Outcome.VALUE,
        balance.net_formation_g,
        balance.start_hours,
        balance.end_hours,
        opening_amount=balance.opening_amount,
        volume_correction=balance.volume_correction,
        volume_warning=balance.volume_warning,
    )


def _yield(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    result = species_yield(
        record,
        formed="formed_concentration",
        consumed="consumed_concentration",
        start_hours=start,
        end_hours=end,
        max_bracket_gap_hours=parameters.max_bracket_gap_hours,
    )
    if isinstance(result, Refusal):
        return result
    span = result.formed
    return BalanceReduction(
        Outcome.VALUE,
        result.value_g_per_g,
        span.start_hours,
        span.end_hours,
        volume_correction=span.volume_correction,
        volume_warning=span.volume_warning or result.consumed.volume_warning,
    )


def _growth(
    record: ReactorRecord, start: float, end: float, parameters: BalanceParameters
) -> BalanceReduction | Refusal:
    corrected = corrected_log_amounts(
        record, "concentration", start, end, max_bracket_gap_hours=parameters.max_bracket_gap_hours
    )
    if isinstance(corrected, Refusal):
        return corrected
    fit = RateFit(logarithmic=False)
    for time, value in zip(corrected.times_hours, corrected.values, strict=True):
        fit.add(time, value)
    reduced = fit.finish()
    return BalanceReduction(
        reduced.outcome, reduced.value, fit.start, fit.end, reduced.reason, reduced.fit
    )


@dataclass(frozen=True, slots=True)
class BalanceMethodDefinition:
    """A balance method's version, its reduction and what its uncertainty covers.

    ``logged_role`` is the input whose observations that are not positive are left out of
    a log and counted as ``nonpositive``.
    """

    version: int
    reduce: Callable[[ReactorRecord, float, float, BalanceParameters], BalanceReduction | Refusal]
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
    "specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=True),
        interval_withheld="not_propagated_through_balance",
    ),
    "mean_specific_rate:v1": BalanceMethodDefinition(
        1,
        partial(reduce_specific_rate, fitted=False),
        interval_withheld="not_propagated_through_balance",
    ),
}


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
    context = input_context_reason(spec_input, window, run_input)
    return unit.reason if isinstance(unit, Unresolved) else context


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


@dataclass(frozen=True, slots=True)
class Admitted:
    """The balance's input series and the bounds of its selected window."""

    result: BalanceResult
    series: Mapping[str, Series]
    bounds: tuple[float, float]
    censored_assays: tuple[CensoredAssay, ...]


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
    unused: Collection[str] = (),
    dimensionless: Collection[str] = (),
    calibrations: Mapping[UUID, RunCalibrationRead] = NO_CALIBRATIONS,
    logged: str | None = None,
    opening_hours: float | None = None,
    censored_role: str | None = None,
) -> BalanceResult | Admitted:
    """Bucket every input's observations and return the readings the balance reads.

    ``result`` is the method's empty result on the run of ``one_run``. A contributing input
    with unresolved context returns it with that reason and role before bucketing.
    A contributing non-finite reading returns it with every input's buckets.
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
            return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=key)

    bounds = _bounds(spec, [inputs[key] for key in active])
    if opening_hours is not None:
        bounds = (min(opening_hours, bounds[1]), bounds[1])
    quality = frozenset(spec.selection.quality)
    accounting = dict(result.accounting)
    series: dict[str, Series] = {}
    censored_assays: tuple[CensoredAssay, ...] = ()
    unassayed_delivery = {
        entry_key(index, "delivered")
        for index, entry in enumerate(spec.species)
        if entry.sort == "unassayed" and "delivered" in entry.inputs
    }
    for key in active:
        run_input = inputs[key]
        if key in unused and isinstance(run_input.acquisition, Unresolved):
            continue
        observation_bounds = (-math.inf, bounds[1]) if key in unassayed_delivery else bounds
        accounting[key], points, censored = classify_balance_observations(
            run_input,
            quality,
            observation_bounds,
            online=key not in offline,
            logged=key == logged,
            allow_left_censored=key == censored_role and active[key].source_kind == "assay_results",
        )
        if key in unused:
            continue
        if key in used:
            points = biomass_from_optical_density(points, used[key])
        series[pairs.get(key, key)] = Series.from_points(points)
        if censored:
            censored_assays = censored
    result = replace(result, accounting=accounting, calibrations=used)
    non_finite = next(
        (key for key in active if key not in unused and accounting[key].non_finite), None
    )
    if non_finite is not None:
        reason = ReasonCode.NON_FINITE_VALUE
        return replace(result, outcome=REASON_OUTCOME[reason], reason=reason, role=non_finite)
    return Admitted(result, series, bounds, censored_assays)


def _record(
    series: Mapping[str, Series],
    opening: OpeningContext | None,
    names: Mapping[str, str],
    withdrawals: Withdrawals | None,
) -> ReactorRecord:
    return ReactorRecord(
        volume=MeasuredVolume(series["volume"], VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={
            names.get(role, role): series[role] for role in series if role in CONCENTRATION_ROLES
        },
        sampled_volume_l=series.get("sampled_volume"),
        delivered_g={
            names.get(role, role): series[delivered]
            for role, delivered in SPECIES_ROLES.items()
            if role in series and delivered in series
        },
        opening=opening,
        withdrawals=withdrawals.withdrawals if withdrawals else None,
        harvested=withdrawals.harvested if withdrawals else (),
        final_harvest_hours=withdrawals.final_harvest_hours if withdrawals else None,
    )


def _refusal_role(refusal: Refusal, result: BalanceResult) -> str | None:
    if refusal.reason is RefusalReason.NO_VOLUME_CHANNEL or refusal.channel is Channel.VOLUME:
        return "volume"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if result.method == "net_formation:v1" and refusal.species is not None:
        return "delivered" if refusal.channel is Channel.DELIVERED else "concentration"
    species = next((role for role in CONCENTRATION_ROLES if role == refusal.species), None)
    if species is not None and refusal.channel is Channel.DELIVERED:
        return SPECIES_ROLES.get(species)
    if species == "formed_concentration" and "formed_optical_density" in result.calibrations:
        return "formed_optical_density"
    return species


def evaluate_balance(
    spec: ScientificSpecV2,
    inputs: Mapping[BalanceRole, RunEvaluationInput],
    *,
    calibrations: Mapping[UUID, RunCalibrationRead] = NO_CALIBRATIONS,
    opening: OpeningContext | None = None,
    formation_species: str | None = None,
    withdrawals: Withdrawals | None = None,
) -> BalanceResult:
    """Evaluate one run's balance quantity from one resolved input per role.

    The inputs must already be on one clock: the balance places online readings at
    observation times, and nothing here checks a source or an origin. Each input's values
    are in its role's basis (g/L, g or L), which the caller converted to. Optical density
    values are in the metric's canonical unit. Every input's
    observations land in the evaluator's buckets in their order; an online reading outside
    the readings that bracket the window is ``outside_window``. A balance refusal is a
    no-result reason of the same name, with the role and the time or segment that decided it.
    Run formation also needs the species code and uses the run's opening context.
    An element closure is ``scientific_closure.evaluate_closure``'s and a mass closure
    ``scientific_mass.evaluate_mass_closure``'s.

    Raises:
        ValueError: the spec is a closure or a mass closure, or the inputs contradict the
            spec or each other: roles other than the spec's, inputs of different runs or
            phase instances, dimensionless values, an observation from another
            acquisition, or a reason in the wrong slot.
    """
    method = spec.calculation.method
    if method == "closure:v1":
        raise ValueError("a closure is evaluated by evaluate_closure")
    if method == "mass_closure:v1":
        raise ValueError("a mass closure is evaluated by evaluate_mass_closure")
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
    opening_role = None
    censored_role = None
    if method == "net_formation:v1":
        if not formation_species:
            raise ValueError("net formation requires the concentration metric's species code")
        opening = opening or OpeningContext(empty.run_id)
        opening_role = "concentration"
        if formation_species in opening.substrates:
            censored_role = opening_role
    elif isinstance(spec.calculation, SpecificRateCalculation):
        opening_role = "species"
        if spec.calculation.parameters.direction == "consumption":
            censored_role = opening_role
        if opening is not None and formation_species is not None:
            declaration = opening.declarations.get(formation_species)
            opening = replace(
                opening,
                declarations={"species": declaration} if declaration is not None else {},
                substrates=frozenset({"species"})
                if formation_species in opening.substrates
                else frozenset(),
            )
        formation_species = None
    else:
        opening, formation_species = None, None
        if method == "yield:v1":
            censored_role = "consumed_concentration"
    if opening is not None and opening.run_id != empty.run_id:
        raise ValueError("the opening context belongs to another run")
    names = {opening_role: formation_species} if opening_role and formation_species else {}
    admitted = admit_inputs(
        empty,
        spec,
        keyed,
        offline=CONCENTRATION_ROLES | OPTICAL_DENSITY_ROLES.keys(),
        calibrations=calibrations,
        logged=definition.logged_role,
        opening_hours=opening.inoculation_hours
        if method == "net_formation:v1" and opening is not None
        else None,
        censored_role=censored_role,
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    if (
        opening is not None
        and opening_role is not None
        and spec.inputs[opening_role].source_kind == "assay_results"
    ):
        quality = frozenset(spec.selection.quality)
        origins = {
            observation.time_hours: observation.origin_id
            for observation in inputs[opening_role].observations
            if observation.time_hours is not None
            and observation.quality in quality
            and observation.censoring is None
            and observation.value is not None
            and math.isfinite(observation.value)
        }
        opening = replace(opening, assay_origins={names.get(opening_role, opening_role): origins})
    record = _record(admitted.series, opening, names, withdrawals)
    parameters = spec.calculation.parameters

    def reduce(given: ReactorRecord) -> BalanceReduction | Refusal:
        return definition.reduce(given, *admitted.bounds, parameters)

    if admitted.censored_assays and censored_role is not None:
        reduced = reduce_bounded(
            record,
            method,
            parameters,
            admitted.bounds,
            names.get(censored_role, censored_role),
            admitted.censored_assays,
            reduce,
        )
    else:
        reduced = reduce(record)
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
        opening_amount=reduced.opening_amount,
        volume_correction=reduced.volume_correction,
        volume_warning=reduced.volume_warning,
        bounds=reduced.bounds,
        display_value=reduced.bounds.display_value if reduced.bounds is not None else None,
    )
