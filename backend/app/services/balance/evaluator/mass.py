"""Evaluate a run's mass closure from its declarations and admitted measurements."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Literal
from uuid import UUID

from app.core.withdrawal_kinds import HARVEST_KINDS, WithdrawalKind
from app.schemas.balance_roles import MetricIdentity, balance_role_problems
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.gas_specs import CompositionGas
from app.schemas.run_solutions import SolutionNotBuilt
from app.services.balance.evaluator.admission import admit_inputs
from app.services.balance.evaluator.evaluation import BalanceEvaluation, BalanceMethodDefinition
from app.services.balance.evaluator.gas import fraction_inputs, gas_totals, unused_gas_inputs
from app.services.balance.evaluator.results import BalanceReason, BalanceResult, refused
from app.services.balance.kernel import (
    CARBON_DIOXIDE,
    OXYGEN,
    BalanceRefused,
    Channel,
    Coverage,
    GasFractionRefusal,
    GasTotals,
    MassClosure,
    MeasuredVolume,
    Pairs,
    ReactorRecord,
    Refusal,
    RefusalReason,
    SampleOrderAssumption,
    Series,
    WeightOverDensity,
    WithdrawalSource,
    event_in_window,
    independent_mass_basis,
    mass_closure,
)
from app.services.balance.run_facts import (
    BottleReversal,
    RunFacts,
    apply_vessel_facts,
    declared_density,
    declared_evaporation,
    solution_delivery,
)
from app.services.scientific_methods import (
    REASON_OUTCOME,
    Outcome,
    ReasonCode,
)
from app.services.solution_strengths import SOLUTION_DENSITY_MISSING, SOLUTION_UNIT_NOT_AMOUNT


def _grams(amount: float, weighed: bool, path: str, density: float | None) -> float:
    if weighed:
        return amount
    if density is None:
        raise BalanceRefused(Refusal(SOLUTION_DENSITY_MISSING, Channel.DELIVERED, solution=path))
    return amount * density


def _solution_mass(
    facts: RunFacts,
    record: ReactorRecord,
    channels: Mapping[UUID, Series],
    start: float,
    end: float,
    gap: float,
) -> dict[str, Series | Pairs]:
    delivered: dict[str, Series | Pairs] = {}
    for solution in facts.solutions:
        declaration = solution.declaration
        path = f"solutions.{declaration.name}"
        density = declaration.density

        factor = density.g_per_l if density is not None else None
        if solution.channel_kind is not None:
            item = solution_delivery(solution, record, channels, gap)
            delivered[path] = Series(
                item.amount.times_hours,
                [_grams(amount, item.weighed, path, factor) for amount in item.amount.values],
            )
        else:
            if (
                isinstance(solution.strengths, SolutionNotBuilt)
                and solution.strengths.code == SOLUTION_UNIT_NOT_AMOUNT
            ):
                raise BalanceRefused(
                    Refusal(SOLUTION_UNIT_NOT_AMOUNT, Channel.DELIVERED, solution=path)
                )
            pairs = tuple(
                (time, _grams(amount, weighed, path, factor))
                for time, amount, weighed in solution.addition_amounts
                if event_in_window(time, start, end, record.sample_order)
            )
            if pairs:
                delivered[path] = pairs
    return delivered


def _reduce(
    spec: ScientificSpecV2,
    series: Mapping[str, Series],
    bounds: tuple[float, float],
    identities: Mapping[UUID, MetricIdentity],
    facts: RunFacts,
    channels: Mapping[UUID, Series],
) -> tuple[MassClosure | Refusal, GasTotals | Literal["gas"] | None]:
    sampled_volume = series.get("sampled_volume")
    withdrawals = facts.withdrawals_for(sampled_volume, require_complete_harvests=False)
    record = apply_vessel_facts(
        ReactorRecord(volume=None, concentrations_g_per_l={}, sampled_volume_l=sampled_volume),
        facts,
        channels,
        withdrawals,
    )
    volume, declaration = record.volume, facts.volume
    if volume is None or declaration is None:
        return Refusal(RefusalReason.NO_VOLUME_CHANNEL, Channel.VOLUME), None
    density = (
        declared_density(declaration.density, channels)
        if isinstance(volume, MeasuredVolume)
        else None
    )
    try:
        independent, _ = independent_mass_basis(volume, density)
    except BalanceRefused as error:
        return error.refusal, None
    clock = (
        independent.broth_mass_g
        if isinstance(independent, WeightOverDensity)
        else independent.litres
    ).times_hours
    if len(clock) < 2:
        return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS, Channel.VOLUME), None
    start, end = (clock[0], clock[-1]) if bounds[0] == float("-inf") else bounds
    if record.final_harvest_hours is not None:
        end = min(end, record.final_harvest_hours)
        if end <= start:
            return Refusal(RefusalReason.INSUFFICIENT_OBSERVATIONS), None
    exchanges = {
        code: series[role]
        for code, role in ((OXYGEN, "oxygen_uptake"), (CARBON_DIOXIDE, "carbon_dioxide_release"))
        if role in series
    }
    gap = spec.calculation.parameters.max_bracket_gap_hours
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
    try:
        delivered = _solution_mass(facts, record, channels, start, end, gap)
    except BalanceRefused as error:
        return error.refusal, gas
    except BottleReversal as error:
        return Refusal(
            RefusalReason.BOTTLE_REVERSAL,
            Channel.DELIVERED,
            time_hours=error.time_hours,
            solution=f"solutions.{error.solution}",
            size_g=error.size_g,
        ), gas
    evaporation = declared_evaporation(declaration, channels)
    if evaporation is None and declaration.evaporation is not None:
        return Refusal(RefusalReason.NO_ONLINE_BRACKET, Channel.REMOVED), gas
    unmeasured_harvests = tuple(
        sample.sample_time_hours
        for sample in facts.samples
        if sample.withdrawal_kind == WithdrawalKind.PARTIAL_HARVEST
        and (sample.sample_time_hours is None or sample.volume_ml is None)
    )
    closure = mass_closure(
        record,
        start,
        end,
        delivered_g=delivered,
        gas_exchange_g=exchanges,
        absent=spec.absent_gases,
        evaporation=evaporation,
        unmeasured_partial_harvests=unmeasured_harvests,
        density=density,
        max_bracket_gap_hours=gap,
    )
    return closure, gas


def _order_assumption(facts: RunFacts, closure: MassClosure) -> SampleOrderAssumption | None:
    """Only events at the ledger boundaries can move into or out of the interval."""
    bounds = {closure.start_hours, closure.end_hours}
    samples = {
        sample.sample_time_hours
        for sample in facts.samples
        if sample.sample_time_hours in bounds
        and (
            sample.withdrawal_kind in HARVEST_KINDS
            or closure.withdrawal_source is WithdrawalSource.SAMPLES
        )
    }
    additions = {
        time
        for solution in facts.solutions
        for time, _, _ in solution.addition_amounts
        if time in bounds
    }
    return facts.order_assumption(len(samples), len(additions))


def _refusal_role(spec: ScientificSpecV2, refusal: Refusal) -> str | None:
    """Return the input responsible for a refusal from the mass ledger."""
    if refusal.channel is Channel.VOLUME:
        return "run.volume"
    if refusal.channel is Channel.DENSITY:
        return "run.density"
    if refusal.channel is Channel.SAMPLED_VOLUME:
        return "sampled_volume"
    if refusal.species in (OXYGEN, CARBON_DIOXIDE):
        if spec.gas is not None:
            return "gas"
        return "oxygen_uptake" if refusal.species == OXYGEN else "carbon_dioxide_release"
    if refusal.channel is Channel.DELIVERED:
        return refusal.solution or refusal.species
    if refusal.channel is Channel.REMOVED:
        return "run.evaporation"
    return None


def evaluate_mass(
    evaluation: BalanceEvaluation, definition: BalanceMethodDefinition
) -> BalanceResult:
    """Evaluate the run's broth mass closure and retain its ledger and input evidence."""
    spec, facts, channels = evaluation.spec, evaluation.facts, evaluation.channels
    identities = evaluation.identities
    if problems := balance_role_problems(spec, identities):
        raise ValueError(f"the metrics do not fit the spec: {problems}")
    empty = evaluation.empty_result(definition, run_id=facts.opening.run_id)
    if facts.volume is None or facts.volume.metric_id not in channels:
        return refused(empty, Refusal(RefusalReason.NO_VOLUME_CHANNEL), "run.volume")
    admitted = admit_inputs(
        empty,
        spec,
        evaluation.inputs,
        offline=(),
        run_window=evaluation.run_window,
        unused=unused_gas_inputs(spec.gas) if isinstance(spec.gas, CompositionGas) else (),
        dimensionless=set() if spec.gas is None else fraction_inputs(spec.gas),
    )
    if isinstance(admitted, BalanceResult):
        return admitted
    closure, gas = _reduce(
        spec,
        admitted.series,
        admitted.bounds,
        identities,
        facts,
        channels,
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
        sample_order_assumption=_order_assumption(facts, closure),
    )
    if closure.coverage is Coverage.PARTIAL:
        return replace(result, reason=BalanceReason.PARTIAL_COVERAGE)
    return replace(result, outcome=Outcome.VALUE, value=closure.closure)
