"""Evaluate balance runs with their declared channels and gas sources."""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from uuid import UUID

from app.core.withdrawal_kinds import HARVEST_KINDS, WithdrawalKind
from app.db.seeds.cell_units import CELL_DAYS_PER_LITER, MILLION_CELL_DAYS_PER_MILLILITER
from app.schemas.balance_roles import (
    MetricIdentity,
    SpeciesIdentity,
    balance_role_problems,
    cell_rate_unit,
)
from app.schemas.balance_specs import ClosureCalculation, ScientificSpecV2, spec_inputs
from app.schemas.gas_specs import EXCHANGE_SPECIES, CompositionGas, GasFromRunDeclaration
from app.schemas.retained_balance import RunFactRefusal
from app.schemas.retained_balance_results import ReportedIVCD
from app.schemas.run_gas import RunGasSourceDeclare
from app.services.balance.evaluator.admission import classify_balance_observations
from app.services.balance.evaluator.evaluation import BalanceEvaluation
from app.services.balance.evaluator.gas import gas_totals, unused_gas_inputs
from app.services.balance.evaluator.methods import BALANCE_METHODS, method_implementation_digest
from app.services.balance.evaluator.productivity import productivity_refusal
from app.services.balance.evaluator.results import (
    RUN_FACT_ACQUISITION_NONE,
    RUN_FACT_GAS_CONFLICT,
    BalanceInputAccounting,
    BalanceReason,
    BalanceResult,
    refused,
    refused_run_fact,
)
from app.services.balance.kernel import (
    GasTotals,
    Refusal,
    RefusalReason,
    Series,
    WithdrawalSource,
    window_change,
)
from app.services.balance.run_facts import RunFacts
from app.services.balance_clock import time_key
from app.services.scientific_methods import (
    REASON_OUTCOME,
    Outcome,
    ReasonCode,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
)
from app.services.unit_conversion import ConversionOverflowError, normalize_value

REPORTED_IVCD_INPUT = "run.reported_ivcd"


@dataclass(frozen=True, slots=True)
class RunChannels:
    """Run-owned inputs and lazy access to the selected observations and volume window."""

    metric_ids: Mapping[str, UUID]
    reasons: Mapping[str, tuple[ReasonCode, float | None]]
    volume_window: Callable[[], ResolvedInterval | None]
    gas_source: RunGasSourceDeclare | None
    refusal: RunFactRefusal | None
    read: Callable[[str], RunEvaluationInput]
    harvest: ResolvedEventInstant | Unresolved | None = None


def _closure_reads_gas(spec: ScientificSpecV2) -> bool:
    calculation = spec.calculation
    return calculation.method == "mass_closure:v1" or (
        isinstance(calculation, ClosureCalculation) and calculation.uses_gas
    )


def gas_source_conflict(
    spec: ScientificSpecV2, source: RunGasSourceDeclare | None
) -> RunFactRefusal | None:
    """Name the conflicting declarations when the spec and run supply gas evidence."""
    if (
        source is None
        or isinstance(spec.gas, GasFromRunDeclaration)
        or not _closure_reads_gas(spec)
    ):
        return None
    given = [f"spec.inputs.{key}" for key in EXCHANGE_SPECIES if key in spec.inputs]
    if spec.gas is not None:
        given.append("spec.gas")
    if spec.absent_gases:
        given.append("spec.absent_gases")
    if not given:
        return None
    return RunFactRefusal(
        reason=RUN_FACT_GAS_CONFLICT, role="run.gas_source", sources=(*given, "run.gas_source")
    )


def effective_spec(spec: ScientificSpecV2, source: RunGasSourceDeclare | None) -> ScientificSpecV2:
    """Resolve the gas form for evaluation while retaining the authored spec."""
    if isinstance(spec.gas, GasFromRunDeclaration) and not _closure_reads_gas(spec):
        return spec.model_copy(update={"gas": None})
    if source is not None and (
        isinstance(spec.gas, GasFromRunDeclaration)
        or (_closure_reads_gas(spec) and gas_source_conflict(spec, source) is None)
    ):
        return spec.model_copy(update={"gas": consumed_gas(source.gas)})
    return spec


def consumed_gas(gas: CompositionGas) -> CompositionGas:
    """Keep the gas fields the selected composition basis consumes."""
    unused = unused_gas_inputs(gas)
    lines = {
        name: line.model_copy(
            update={
                field: None for field in ("inert", "water") if f"gas.lines.{name}.{field}" in unused
            }
        )
        for name, line in gas.lines.items()
    }
    outlet = gas.outlet.model_copy(
        update={field: None for field in ("inert", "water") if f"gas.outlet.{field}" in unused}
    )
    return gas.model_copy(update={"lines": lines, "outlet": outlet})


def _reported_ivcd(
    run_input: RunEvaluationInput,
    quality: frozenset[str],
    start: float,
    end: float,
    max_bracket_gap_hours: float,
) -> tuple[BalanceInputAccounting, ReportedIVCD | Refusal]:
    accounting, readings, _ = classify_balance_observations(
        run_input, quality, (start, end), online=True, logged=False, allow_left_censored=False
    )
    series = Series.from_points((time, value) for time, value, _ in readings)
    cap = time_key(max_bracket_gap_hours)
    assert cap is not None
    for time in (start, end):
        left = time_key(max((t for t in series.times_hours if t <= time), default=None))
        right = time_key(min((t for t in series.times_hours if t >= time), default=None))
        if left is None or right is None:
            return accounting, Refusal(RefusalReason.NO_ONLINE_BRACKET)
        # Subtracting binary hours can put a bracket exactly at the cap over it (36.2 - 12.2 > 24).
        if right - left > cap:
            return accounting, Refusal(RefusalReason.BRACKET_TOO_WIDE)
    diff, times = window_change(series, start, end)
    if not math.isfinite(diff):
        return accounting, Refusal(RefusalReason.OUT_OF_RANGE)
    try:
        value = normalize_value(diff, MILLION_CELL_DAYS_PER_MILLILITER, CELL_DAYS_PER_LITER)
    except ConversionOverflowError:
        return accounting, Refusal(RefusalReason.OUT_OF_RANGE)
    assert value is not None
    return accounting, ReportedIVCD(
        time_hours=times[-1], value_cell_days_per_l=value, reading_times_hours=times
    )


def evaluate_balance_run(
    spec: ScientificSpecV2,
    run_id: UUID,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
    *,
    facts: RunFacts,
    run: RunChannels,
) -> BalanceResult:
    """Admit a run's channels and evaluate its resolved balance spec."""
    facts.check_run(run_id)
    spec = effective_spec(spec, run.gas_source)
    method = spec.calculation.method
    run_accounting: dict[str, BalanceInputAccounting] = {}
    base = BalanceResult(
        run_id,
        method,
        Outcome.MISSING,
        run_accounting,
        operation_mode=facts.operation_mode,
        evaluator_version=BALANCE_METHODS[method].version,
        implementation_digest=method_implementation_digest(method),
    )
    if method == "volumetric_productivity:v1":
        if failure := productivity_refusal(base, facts, run.harvest):
            return failure
    if refusal := run.refusal:
        if (
            method == "mass_closure:v1"
            and refusal.role == "run.volume"
            and refusal.reason == RUN_FACT_ACQUISITION_NONE
        ):
            return refused(base, Refusal(RefusalReason.NO_VOLUME_CHANNEL), refusal.role)
        return refused_run_fact(base, refusal)
    if problems := balance_role_problems(spec, identities, species):
        return refused(base, Refusal("balance_role_invalid"), next(iter(problems)))
    base = replace(base, unit=cell_rate_unit(spec, identities, species))
    quality = frozenset(spec.selection.quality)
    channels: dict[UUID, Series] = {}
    gas_series: dict[str, Series] = {}
    needed = spec_inputs(spec)
    for key, metric_id in sorted(run.metric_ids.items()):
        if key == REPORTED_IVCD_INPUT:
            continue
        reason = run.reasons.get(key)
        if key.startswith("gas.") and key in needed and reason is None:
            continue
        if reason is not None:
            code, time_hours = reason
            return replace(
                base,
                outcome=REASON_OUTCOME[code],
                reason=code,
                role=key,
                time_hours=time_hours,
            )
        accounting, readings, _ = classify_balance_observations(
            run.read(key),
            quality,
            (-math.inf, math.inf),
            online=False,
            logged=False,
            allow_left_censored=False,
        )
        run_accounting[key] = accounting
        if accounting.non_finite:
            reason = ReasonCode.NON_FINITE_VALUE
            return replace(base, outcome=REASON_OUTCOME[reason], reason=reason, role=key)
        series = Series.from_points((time, value) for time, value, _ in readings)
        if key.startswith("gas."):
            gas_series[key] = series
        else:
            channels[metric_id] = series
    inputs = {key: run.read(key) for key in needed}
    gas = None
    if gas_series:
        source = run.gas_source
        assert source is not None
        gas = gas_totals(
            consumed_gas(source.gas),
            gas_series,
            identities,
            max_bracket_gap_hours=spec.calculation.parameters.max_bracket_gap_hours,
        )
        if isinstance(gas, Refusal):
            return refused(base, gas, "run.gas_source")
    result = evaluate_balance_spec(
        spec,
        inputs,
        identities,
        species,
        facts=facts,
        channels=channels,
        gas_totals=gas,
        run_window=run.volume_window() if method == "mass_closure:v1" else None,
        harvest=run.harvest,
    )
    integrals = result.viable_cell_integrals
    unread = result.unread_inputs
    if integrals is not None and REPORTED_IVCD_INPUT in run.metric_ids:
        if (unresolved := run.reasons.get(REPORTED_IVCD_INPUT)) is not None:
            accounting = BalanceInputAccounting()
            unread = (*unread, REPORTED_IVCD_INPUT)
            reported = Refusal(unresolved[0])
        else:
            assert result.actual_start_hours is not None and result.actual_end_hours is not None
            accounting, reported = _reported_ivcd(
                run.read(REPORTED_IVCD_INPUT),
                quality,
                result.actual_start_hours,
                result.actual_end_hours,
                spec.calculation.parameters.max_bracket_gap_hours,
            )
        run_accounting[REPORTED_IVCD_INPUT] = accounting
        integrals = integrals.model_copy(
            update={"reported_reason": reported.reason}
            if isinstance(reported, Refusal)
            else {"reported": reported}
        )
    return replace(
        result,
        accounting={**result.accounting, **run_accounting},
        unread_inputs=unread,
        viable_cell_integrals=integrals,
    )


def evaluate_balance_spec[InputKey: str](
    spec: ScientificSpecV2,
    inputs: Mapping[InputKey, RunEvaluationInput],
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
    *,
    facts: RunFacts,
    channels: Mapping[UUID, Series],
    gas_totals: GasTotals | None = None,
    run_window: ResolvedInterval | None = None,
    harvest: ResolvedEventInstant | Unresolved | None = None,
) -> BalanceResult:
    """Evaluate one run's spec and attach the method's implementation identity.

    Inputs use the keys from ``spec_inputs``, one clock, and each role's calculation
    basis. Optical density values are in the metric's canonical unit. Closures use
    their declared gas inputs. Run gas totals supply volume corrections for amount
    methods, and a resolved volume window supplies phase bounds for mass closure.
    """
    method = spec.calculation.method
    definition = BALANCE_METHODS[method]
    keyed: dict[str, RunEvaluationInput] = dict(inputs.items())
    evaluation = BalanceEvaluation(
        spec, keyed, identities, species, facts, channels, gas_totals, run_window, harvest
    )
    result = definition.evaluate(evaluation, definition)
    if method != "viable_cell_integrals:v1" and facts.samples:
        result = _check_withdrawals(evaluation, result)
    return replace(
        result,
        evaluator_version=definition.version,
        implementation_digest=method_implementation_digest(method),
    )


def _check_withdrawals(evaluation: BalanceEvaluation, result: BalanceResult) -> BalanceResult:
    """Only a missing event counted by this reduction can invalidate its result."""
    start, end = result.actual_start_hours, result.actual_end_hours
    if start is None or end is None:
        return result
    if result.opening_amount is not None:
        start = result.opening_amount.time_hours
    samples = evaluation.facts.interval_samples(start, end)
    draws = [s for s in samples if s.withdrawal_kind not in HARVEST_KINDS]
    measured = any(s.volume_ml is not None and s.volume_ml > 0 for s in draws)
    uses_draws = result.productivity is None and "sampled_volume" not in evaluation.spec.inputs
    for sample in samples:
        time, kind = sample.sample_time_hours, sample.withdrawal_kind
        if time is not None and sample.volume_ml is not None:
            continue
        if kind not in HARVEST_KINDS and (not uses_draws or not measured):
            continue
        if kind == WithdrawalKind.PARTIAL_HARVEST and result.mass_closure is not None:
            # The partial mass ledger already names the missing harvest.
            continue
        empty = replace(
            evaluation.empty_result(BALANCE_METHODS[result.method], run_id=result.run_id),
            accounting=result.accounting,
            unread_inputs=result.unread_inputs,
            unit=result.unit,
        )
        if kind == WithdrawalKind.PARTIAL_HARVEST:
            return replace(
                empty,
                reason=BalanceReason.PARTIAL_COVERAGE,
                role=kind.value,
                time_hours=time,
                message="Harvest time or volume missing",
            )
        if kind == WithdrawalKind.FINAL_HARVEST:
            return refused(
                empty,
                Refusal(RefusalReason.FINAL_HARVEST_WITHDRAWAL_MISSING, time_hours=time),
                kind.value,
            )
        return refused(
            empty,
            Refusal(RefusalReason.ANALYTICAL_WITHDRAWAL_MISSING, time_hours=time),
            "sampled_volume",
        )
    if uses_draws and any(s.volume_ml is None or s.sample_time_hours is None for s in draws):
        source = WithdrawalSource.NOT_SUPPLIED
        return replace(
            result,
            withdrawal_source=source,
            closure=replace(result.closure, withdrawal_source=source) if result.closure else None,
            mass_closure=replace(result.mass_closure, withdrawal_source=source)
            if result.mass_closure
            else None,
        )
    return result
