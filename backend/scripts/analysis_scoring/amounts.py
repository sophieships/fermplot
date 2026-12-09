"""Amount balances and growth on amounts against the generator's truth."""

import math
from dataclasses import replace
from uuid import UUID

import numpy as np

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import (
    BalanceCalculation,
    BalanceMethodName,
    BalanceParameters,
    BalanceRole,
    BalanceSelection,
    ScientificSpecV2,
)
from app.schemas.scientific_specs import AllWindow, IntervalWindow, SpecInput
from app.services.balance.evaluator.methods import evaluate_balance
from app.services.balance.evaluator.results import BalanceResult
from app.services.scientific_methods import Outcome, RunEvaluationInput
from scripts.analysis_scoring.columns import (
    DRY_CELL_WEIGHT,
    MAX_BRACKET_GAP_HOURS,
    SAMPLED_VOLUME,
    VOLUME,
    biomass_readings,
    run_input,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import CorpusRun, ledger_net_formed_g, truth_window
from scripts.analysis_scoring.results import Measured, Refused, RunScore, rate_coverage


def evaluate_run_balance(
    run: CorpusRun,
    method: BalanceMethodName,
    inputs: dict[BalanceRole, RunEvaluationInput],
    window: AllWindow | IntervalWindow,
    *,
    opening_species: str | None = None,
) -> BalanceResult:
    """Evaluate a version 2 balance with the corpus vessel and optional opening assay."""
    roles = {
        role: SpecInput(
            metric_id=UUID(int=index),
            source_kind="assay_results"
            if role == "concentration" and opening_species is not None
            else "measurements",
        )
        for index, role in enumerate(inputs, start=1)
    }
    identities = {given.metric_id: MetricIdentity(None, role) for role, given in roles.items()}
    spec = ScientificSpecV2(
        schema_version=2,
        inputs=roles,
        selection=BalanceSelection(window=window),
        calculation=BalanceCalculation.model_validate(
            {
                "method": method,
                "parameters": BalanceParameters(max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS),
            }
        ),
    )
    facts, channels = vessel_facts(run)
    if opening_species is not None:
        identities[roles["concentration"].metric_id] = MetricIdentity(
            "concentration", opening_species
        )
        inoculations = [e for e in run.truth.get("events", ()) if e["event_type"] == "inoculation"]
        opening = replace(
            facts.opening,
            inoculation_hours=inoculations[0]["time_hours"] if len(inoculations) == 1 else None,
            inoculation_event_count=len(inoculations),
        )
        facts = replace(facts, opening=opening)
    return evaluate_balance(spec, inputs, identities, facts=facts, channels=channels)


def withdrawal_input(run: CorpusRun) -> dict[BalanceRole, RunEvaluationInput]:
    """Return the sampled-volume input when the run exports it."""
    inputs: dict[BalanceRole, RunEvaluationInput] = {}
    if SAMPLED_VOLUME in run.channels:
        inputs["sampled_volume"] = run_input(run.channels[SAMPLED_VOLUME])
    return inputs


def net_formation(run: CorpusRun) -> RunScore:
    """Biomass net formation by Doran's material balance, against the species ledger."""
    truth = ledger_net_formed_g(run, "biomass")
    if truth is None:
        return None
    result = evaluate_run_balance(
        run,
        "net_formation:v1",
        withdrawal_input(run) | {"concentration": run_input(run.channels.get(DRY_CELL_WEIGHT))},
        AllWindow(kind="all"),
        opening_species="biomass",
    )
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, truth)


def _window_dilution_per_hour(run: CorpusRun, start: float, end: float) -> float | None:
    """Mean slope of ``ln V + ∫ dVs / V`` over the volume readings inside a window.

    ``[ln(V_m / V_0) + Σ_k (Vs_k+1 − Vs_k) / V_k] / (τ_m − τ_0)`` over the readings
    ``τ_0 … τ_m`` of the volume channel in ``[start, end]``, with ``Vs`` interpolated
    linearly onto them. ``None`` with fewer than two readings or one that is not positive.
    """
    volume = run.channels.get(VOLUME)
    if volume is None:
        return None
    times = np.array(volume.times_hours)
    inside = (times >= start) & (times <= end)
    times = times[inside]
    volumes = np.array(volume.values)[inside]
    if len(times) < 2 or np.any(volumes <= 0):
        return None
    sampled_readings = run.channels.get(SAMPLED_VOLUME)
    sampled = (
        np.zeros_like(times)
        if sampled_readings is None
        else np.interp(times, sampled_readings.times_hours, sampled_readings.values)
    )
    change = math.log(volumes[-1] / volumes[0]) + float(np.sum(np.diff(sampled) / volumes[:-1]))
    return change / float(times[-1] - times[0])


def _truth_window_growth(run: CorpusRun) -> tuple[float, BalanceResult] | Refused | None:
    truth = truth_window(run)
    if truth is None:
        return None
    mu, start, end = truth
    result = evaluate_run_balance(
        run,
        "growth_rate_on_amounts:v1",
        withdrawal_input(run) | {"concentration": run_input(biomass_readings(run))},
        IntervalWindow(kind="interval", start_hours=start, end_hours=end),
    )
    if result.outcome is not Outcome.VALUE:
        return Refused(str(result.reason))
    dilution = _window_dilution_per_hour(run, start, end)
    if dilution is None:
        return Refused("no_volume_readings_in_window")
    return mu + dilution, result


def growth_on_amounts(run: CorpusRun) -> RunScore:
    """Growth on biomass amounts over the truth window, against truth plus window dilution."""
    evaluated = _truth_window_growth(run)
    if evaluated is None or isinstance(evaluated, Refused):
        return evaluated
    truth, result = evaluated
    assert result.value is not None, "a successful rate fit gives a slope"
    return Measured(result.value, truth)


def growth_on_amounts_interval_coverage(run: CorpusRun) -> RunScore:
    """Score the 95% interval on the corrected log-amount slope against the amount truth."""
    evaluated = _truth_window_growth(run)
    if evaluated is None or isinstance(evaluated, Refused):
        return evaluated
    truth, result = evaluated
    return rate_coverage(result, truth)
