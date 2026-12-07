"""Evaluate a broth mass closure of an open reactor from a version 2 spec.

The arithmetic is ``reactor_mass``'. This module builds the ledger's volume, density,
solutions and gas from the admitted readings and turns a partial closure and every refusal
into a no-result reason (``docs/contracts/reactor-closure.md``, "Balance method").
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Literal
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity, balance_role_problems
from app.schemas.balance_specs import (
    ClosureDensityConstant,
    ClosureDensityValue,
    MassClosureCalculation,
    MassClosureParameters,
    ScientificSpecV2,
)
from app.schemas.gas_specs import CompositionGas
from app.services.reactor_elements import CARBON_DIOXIDE, OXYGEN, Coverage
from app.services.reactor_gas import GasFractionRefusal
from app.services.reactor_gas_record import GasTotals
from app.services.reactor_mass import MassClosure, mass_closure
from app.services.reactor_record import (
    ControllerVolume,
    Density,
    DensityConstant,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    ReactorRecord,
    ReconstructedVolume,
    Series,
    VolumeReading,
    WeightOverDensity,
    WorkingVolume,
)
from app.services.reactor_refusals import Channel, Refusal, RefusalReason
from app.services.run_balance_inputs import RunFacts
from app.services.scientific_balance_admission import admit_inputs, one_run
from app.services.scientific_balance_results import BalanceReason, BalanceResult, refused
from app.services.scientific_gas import fraction_inputs, gas_totals, unused_gas_inputs
from app.services.scientific_methods import (
    REASON_OUTCOME,
    Outcome,
    ReasonCode,
    RunEvaluationInput,
)


def _density(parameters: MassClosureParameters, series: Mapping[str, Series]) -> Density:
    density = parameters.density
    if isinstance(density, ClosureDensityConstant):
        return DensityConstant(density.constant, density.source)
    if isinstance(density, ClosureDensityValue):
        return DensityValue(density.g_per_l, density.window.start_hours, density.window.end_hours)
    return DensitySeries(series["density"])


def _volume(
    parameters: MassClosureParameters, series: Mapping[str, Series]
) -> tuple[WorkingVolume, Density | None]:
    source = parameters.volume_source
    if source == "weight_over_density":
        scale, tare = series["vessel_mass"], parameters.tare_g
        assert tare is not None
        mass = Series(scale.times_hours, [reading - tare for reading in scale.values])
        return WeightOverDensity(mass, _density(parameters, series)), None
    litres = series["volume"]
    if source == "measured":
        assert parameters.volume_reading is not None
        return MeasuredVolume(litres, VolumeReading(parameters.volume_reading)), _density(
            parameters, series
        )
    if source == "controller":
        return ControllerVolume(litres), None
    return ReconstructedVolume(litres, "not_counted"), None


def _reduce(
    spec: ScientificSpecV2,
    parameters: MassClosureParameters,
    series: Mapping[str, Series],
    bounds: tuple[float, float],
    identities: Mapping[UUID, MetricIdentity],
    operation_mode: str | None,
) -> tuple[MassClosure | Refusal, GasTotals | Literal["gas"] | None]:
    """Return the mass ledger and any gas form evidence over the selected window."""
    volume, density = _volume(parameters, series)
    if isinstance(volume, (ControllerVolume, ReconstructedVolume)):
        return Refusal(RefusalReason.END_MASS_NOT_INDEPENDENT, Channel.VOLUME), None
    if isinstance(volume, MeasuredVolume) and volume.reading is VolumeReading.GASSED_LEVEL:
        return Refusal(RefusalReason.GASSED_LEVEL, Channel.VOLUME), None
    clock = (
        volume.broth_mass_g if isinstance(volume, WeightOverDensity) else volume.litres
    ).times_hours
    if len(clock) < 2:
        return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, Channel.VOLUME), None
    start, end = (clock[0], clock[-1]) if bounds[0] == float("-inf") else bounds
    exchanges = {
        code: series[role]
        for code, role in ((OXYGEN, "oxygen_uptake"), (CARBON_DIOXIDE, "carbon_dioxide_release"))
        if role in series
    }
    gap = parameters.max_bracket_gap_hours
    gas = None
    if spec.gas is not None:
        gas = gas_totals(
            spec.gas, series, identities, max_bracket_gap_hours=gap, assay_times=(start, end)
        )
        if isinstance(gas, Refusal):
            return gas, "gas"
        exchanges = {
            OXYGEN: gas.net_oxygen_uptake_g,
            CARBON_DIOXIDE: gas.net_carbon_dioxide_release_g,
        }
    record = ReactorRecord(
        volume=volume,
        concentrations_g_per_l={},
        sampled_volume_l=series.get("sampled_volume"),
        operation_mode=operation_mode,
    )
    closure = mass_closure(
        record,
        start,
        end,
        delivered_g={f"solutions.{name}": series[f"solutions.{name}"] for name in spec.solutions},
        gas_exchange_g=exchanges,
        absent=spec.absent_gases,
        removed_g=series.get("mass_removed"),
        density=density,
        max_bracket_gap_hours=gap,
    )
    return closure, gas


def _refusal_role(spec: ScientificSpecV2, refusal: Refusal) -> str | None:
    """Return the spec input responsible for a refusal from the mass ledger."""
    if refusal.channel is Channel.VOLUME:
        return "vessel_mass" if "vessel_mass" in spec.inputs else "volume"
    if refusal.channel is Channel.DENSITY:
        return "density" if "density" in spec.inputs else None
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if refusal.species in (OXYGEN, CARBON_DIOXIDE):
        if spec.gas is not None:
            return "gas"
        return "oxygen_uptake" if refusal.species == OXYGEN else "carbon_dioxide_release"
    if refusal.channel is Channel.DELIVERED:
        return refusal.species
    if refusal.channel is Channel.REMOVED:
        return "mass_removed"
    return None


def evaluate_mass_closure(
    spec: ScientificSpecV2,
    inputs: Mapping[str, RunEvaluationInput],
    identities: Mapping[UUID, MetricIdentity],
    *,
    facts: RunFacts,
) -> BalanceResult:
    """Evaluate one run's broth mass closure from the spec's roles, solutions and gas.

    ``identities`` are the catalogue facts ``balance_role_problems`` reads. The inputs are
    keyed as ``spec_inputs`` keys them, on one clock and in their basis, as for
    ``evaluate_balance``. A closure that lacks a gas term is ``partial_coverage`` and keeps
    its ledger. A refusal gives the reason and role of the input that decided it.

    Raises:
        ValueError: the spec is not a mass closure, a metric does not fit its input, or the
            inputs contradict the spec or each other as for ``evaluate_balance``.
        KeyError: the catalogue facts lack a metric the spec reads.
    """
    calculation = spec.calculation
    if not isinstance(calculation, MassClosureCalculation):
        raise ValueError(f"{calculation.method} is not evaluated by evaluate_mass_closure")
    if problems := balance_role_problems(spec, identities):
        raise ValueError(f"the metrics do not fit the spec: {problems}")
    empty = BalanceResult(
        one_run(spec, inputs),
        calculation.method,
        Outcome.MISSING,
        {},
        interval_withheld="not_propagated_through_balance",
        operation_mode=facts.operation_mode,
    )
    facts.check_run(empty.run_id)
    admitted = admit_inputs(
        empty,
        spec,
        inputs,
        offline=(),
        unused=unused_gas_inputs(spec.gas) if isinstance(spec.gas, CompositionGas) else (),
        dimensionless=set() if spec.gas is None else fraction_inputs(spec.gas),
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    closure, gas = _reduce(
        spec,
        calculation.parameters,
        admitted.series,
        admitted.bounds,
        identities,
        facts.operation_mode,
    )
    if isinstance(closure, GasFractionRefusal):
        return refused(admitted.result, closure, f"gas.{closure.path}")
    if isinstance(closure, Refusal):
        role = "gas" if gas == "gas" else _refusal_role(spec, closure)
        return refused(admitted.result, closure, role)
    if not (math.isfinite(closure.closure) and math.isfinite(closure.unaccounted_g)):
        reason = ReasonCode.NON_FINITE_VALUE
        return replace(admitted.result, outcome=REASON_OUTCOME[reason], reason=reason)
    assert gas != "gas"
    result = replace(
        admitted.result,
        mass_closure=closure,
        gas=gas,
        actual_start_hours=closure.start_hours,
        actual_end_hours=closure.end_hours,
    )
    if closure.coverage is Coverage.PARTIAL:
        return replace(result, reason=BalanceReason.PARTIAL_COVERAGE)
    return replace(result, outcome=Outcome.VALUE, value=closure.closure)
