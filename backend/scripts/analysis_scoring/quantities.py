"""The scored quantities: what the product computes for one run and what it is compared with.

Each quantity is one function from a run to a measured value, an interval, a refusal, or
``None`` when the run has nothing to score for it. Adding a quantity is one function, one
entry in ``QUANTITIES`` and, for a relative-error or coverage quantity, its limits in
``tolerances.json``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import numpy as np

from app.core.composition import Formula, yield_ceiling_g_per_g
from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import (
    BalanceCalculation,
    BalanceMethodName,
    BalanceParameters,
    BalanceRole,
    BalanceSelection,
    ScientificSpecV2,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.retained_inputs import RetainedRateFit, RetainedScalarResult
from app.schemas.scientific_specs import (
    AllWindow,
    IntervalWindow,
    RateCalculation,
    RateParameters,
    ScalarSpecInput,
    ScientificSpecV1,
    SpecInput,
    SpecOutput,
    SpecSelection,
)
from app.services.growth_suggestion import SuggestionPoint, suggest_growth
from app.services.scientific_balance import evaluate_balance
from app.services.scientific_balance_results import BalanceResult
from app.services.scientific_mass import evaluate_mass_closure
from app.services.scientific_methods import Outcome, RunEvaluationInput, ScalarResult, evaluate
from scripts.analysis_scoring.closures import (
    ETHANOL_FORMULA,
    GLUCOSE_FORMULA,
    ClosureSpec,
    Element,
)
from scripts.analysis_scoring.columns import (
    BASE_DELIVERED,
    BIOMASS_COLUMNS,
    CER,
    DRY_CELL_WEIGHT,
    ETHANOL,
    FEED_DELIVERED,
    GLUCOSE,
    GLUCOSE_DELIVERED,
    GRAMS_PER_KG,
    MAX_BRACKET_GAP_HOURS,
    OUR,
    SAMPLED_VOLUME,
    SERIES,
    VESSEL_WEIGHT,
    VOLUME,
    ScoringMetrics,
    run_input,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings
from scripts.synth_data.organisms.chemistry import biomass

_SERIES_BASIS = SpecOutput(unit_id=SERIES)


@dataclass(frozen=True, slots=True)
class Measured:
    """The product's value for one run and, for a relative-error quantity, its truth."""

    value: float
    truth: float | None = None


@dataclass(frozen=True, slots=True)
class Interval:
    """The product's 95% interval for one run and the truth it should hold."""

    low: float
    high: float
    truth: float

    @property
    def covers(self) -> bool:
        """Whether the truth lies in the closed interval."""
        return self.low <= self.truth <= self.high


@dataclass(frozen=True, slots=True)
class Refused:
    """The run should have a value and the product gave none, with the product's reason."""

    reason: str


RunScore = Measured | Interval | Refused | None


@dataclass(frozen=True, slots=True)
class Quantity:
    """One scored row: relative error against truth, a bound, or interval coverage.

    A bound sets ``ceiling``. A coverage quantity sets ``coverage`` and scores ``Interval``.
    """

    key: str
    score: Callable[[CorpusRun], RunScore]
    ceiling: float | None = None
    coverage: bool = False


def _signature(run: CorpusRun, field: str) -> object:
    return run.truth.get("signatures", {}).get(field)


def _growth_truth(run: CorpusRun) -> float | None:
    mu = _signature(run, "mu_max_fit_1_per_h")
    return float(mu) if isinstance(mu, (int, float)) else None


def _truth_window(run: CorpusRun) -> tuple[float, float, float] | None:
    mu = _growth_truth(run)
    window = _signature(run, "exponential_window_h")
    if mu is None or not isinstance(window, list):
        return None
    start, end = window
    return mu, float(start), float(end)


def _biomass(run: CorpusRun) -> tuple[str, Readings] | None:
    for column in BIOMASS_COLUMNS:
        readings = run.channels.get(column)
        if readings is not None and readings.values:
            return column, readings
    return None


def _balance(
    run: CorpusRun,
    method: BalanceMethodName,
    inputs: dict[BalanceRole, RunEvaluationInput],
    window: AllWindow | IntervalWindow,
) -> BalanceResult:
    roles = {
        role: SpecInput(metric_id=UUID(int=index), source_kind="measurements")
        for index, role in enumerate(inputs, start=1)
    }
    identities = {given.metric_id: MetricIdentity(None, role) for role, given in roles.items()}
    spec = ScientificSpecV2(
        schema_version=2,
        inputs=roles,
        selection=BalanceSelection(window=window),
        calculation=BalanceCalculation(
            method=method,
            parameters=BalanceParameters(max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS),
        ),
    )
    facts, channels = vessel_facts(run)
    return evaluate_balance(spec, inputs, identities, facts=facts, channels=channels)


def _vessel(run: CorpusRun) -> dict[BalanceRole, RunEvaluationInput]:
    inputs: dict[BalanceRole, RunEvaluationInput] = {}
    if SAMPLED_VOLUME in run.channels:
        inputs["sampled_volume"] = run_input(run.channels[SAMPLED_VOLUME])
    return inputs


def growth_chosen_window(run: CorpusRun) -> RunScore:
    """The product's suggested growth rate on the run's biomass, against ``mu_max_fit_1_per_h``."""
    mu = _growth_truth(run)
    if mu is None:
        return None
    biomass = _biomass(run)
    if biomass is None:
        return Refused("no_biomass_metric")
    _column, readings = biomass
    suggestion = suggest_growth(
        [
            SuggestionPoint(time, value, "good")
            for time, value in zip(readings.times_hours, readings.values, strict=True)
        ]
    )
    if suggestion.rate is None:
        return Refused("no_window")
    if suggestion.rate.value is None:
        return Refused(str(suggestion.rate.reason))
    return Measured(suggestion.rate.value, mu)


def _rate_v1(readings: Readings, start: float, end: float) -> ScalarResult:
    spec = ScientificSpecV1(
        input=ScalarSpecInput(metric_id=SERIES, source_kind="measurements"),
        selection=SpecSelection(
            window=IntervalWindow(kind="interval", start_hours=start, end_hours=end)
        ),
        calculation=RateCalculation(
            method="rate:v1",
            parameters=RateParameters(fit="log_linear", input_basis=_SERIES_BASIS),
        ),
        output=_SERIES_BASIS,
    )
    return evaluate(spec, run_input(readings))


def _truth_window_rate(run: CorpusRun) -> tuple[float, ScalarResult] | None:
    truth = _truth_window(run)
    if truth is None:
        return None
    mu, start, end = truth
    biomass = _biomass(run)
    return mu, _rate_v1(Readings((), ()) if biomass is None else biomass[1], start, end)


def growth_truth_window(run: CorpusRun) -> RunScore:
    """``rate:v1`` log-linear on the biomass over ``exponential_window_h``."""
    evaluated = _truth_window_rate(run)
    if evaluated is None:
        return None
    mu, result = evaluated
    if result.outcome is Outcome.VALUE and result.value is not None:
        return Measured(result.value, mu)
    return Refused(str(result.reason))


def growth_interval_coverage(run: CorpusRun) -> RunScore:
    """The 95% interval of the truth-window growth rate, against ``mu_max_fit_1_per_h``."""
    evaluated = _truth_window_rate(run)
    if evaluated is None:
        return None
    mu, result = evaluated
    if result.outcome is not Outcome.VALUE:
        return Refused(str(result.reason))
    retained = RetainedScalarResult.from_result(result)
    interval = rate_interval(retained)
    assert interval is not None and isinstance(retained.fit, RetainedRateFit), (
        "a rate:v1 value retains its uncertainty"
    )
    low, high = interval.interval_low, interval.interval_high
    if low is None or high is None:
        return Refused(retained.fit.standard_error_reason or "non_finite_value")
    return Interval(low, high, mu)


def window_dilution_per_hour(run: CorpusRun, start: float, end: float) -> float | None:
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


def growth_on_amounts(run: CorpusRun) -> RunScore:
    """Growth on biomass amounts over the truth window, against truth plus window dilution."""
    truth = _truth_window(run)
    if truth is None:
        return None
    mu, start, end = truth
    biomass = _biomass(run)
    result = _balance(
        run,
        "growth_rate_on_amounts:v1",
        _vessel(run) | {"concentration": run_input(None if biomass is None else biomass[1])},
        IntervalWindow(kind="interval", start_hours=start, end_hours=end),
    )
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    dilution = window_dilution_per_hour(run, start, end)
    if dilution is None:
        return Refused("no_volume_readings_in_window")
    return Measured(result.value, mu + dilution)


def _yield_on_glucose(run: CorpusRun, formed: Readings | None) -> Measured | Refused:
    inputs = _vessel(run) | {
        "formed_concentration": run_input(formed),
        "consumed_concentration": run_input(run.channels.get(GLUCOSE)),
    }
    if GLUCOSE_DELIVERED in run.channels:
        inputs["consumed_delivered"] = run_input(run.channels[GLUCOSE_DELIVERED], GRAMS_PER_KG)
    result = _balance(run, "yield:v1", inputs, AllWindow(kind="all"))
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value)


def ethanol_yield(run: CorpusRun) -> RunScore:
    """Ethanol on glucose over the run, against ``ethanol_yield_g_per_g``."""
    truth = _signature(run, "ethanol_yield_g_per_g")
    if not isinstance(truth, (int, float)):
        return None
    result = _yield_on_glucose(run, run.channels.get(ETHANOL))
    return result if isinstance(result, Refused) else Measured(result.value, float(truth))


def yield_ceiling_on_glucose(product: Formula) -> float:
    """Return the most grams of ``product`` a gram of glucose gives by the electron balance."""
    ceiling = yield_ceiling_g_per_g(product, GLUCOSE_FORMULA)
    assert ceiling is not None, "a scored product is reduced and has a formula"
    return ceiling


def _formed_on_glucose(run: CorpusRun, formed: str) -> RunScore:
    if formed not in run.channels or GLUCOSE not in run.channels:
        return None
    return _yield_on_glucose(run, run.channels[formed])


def ethanol_yield_ceiling(run: CorpusRun) -> RunScore:
    """Ethanol on glucose over the run, for every run with ethanol and glucose channels."""
    return _formed_on_glucose(run, ETHANOL)


def biomass_yield_ceiling(run: CorpusRun) -> RunScore:
    """Dry cell weight on glucose over the run, for every run with both channels."""
    return _formed_on_glucose(run, DRY_CELL_WEIGHT)


def _ledger_net_formed_g(run: CorpusRun, pool: str) -> float | None:
    amounts = run.truth.get("balance", {}).get("species_ledger", {}).get(pool, {})
    if "formed_g" not in amounts:
        return None
    return amounts["formed_g"] - amounts["consumed_g"]


def biomass_yield(run: CorpusRun) -> RunScore:
    """Dry cell weight on glucose over the run, against the generator's ledger of both pools."""
    formed = _ledger_net_formed_g(run, "biomass")
    glucose = _ledger_net_formed_g(run, "glucose")
    if formed is None or glucose is None or DRY_CELL_WEIGHT not in run.channels:
        return None
    biomass = _biomass(run)
    result = _yield_on_glucose(run, None if biomass is None else biomass[1])
    return result if isinstance(result, Refused) else Measured(result.value, formed / -glucose)


def _closure(run: CorpusRun, element: Element) -> RunScore:
    block = run.truth.get("balance", {}).get("element_closure", {}).get(element)
    if block is None or block["expected"]["closure"] is None:
        return None
    result = ClosureSpec(run, element).evaluate()
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, block["expected"]["closure"])


def carbon_closure(run: CorpusRun) -> RunScore:
    """``closure:v1`` of carbon over the run, against the truth's expected carbon closure."""
    return _closure(run, "carbon")


def electron_closure(run: CorpusRun) -> RunScore:
    """``closure:v1`` of electrons over the run against the truth's expected closure."""
    return _closure(run, "electrons")


def broth_mass_closure(run: CorpusRun) -> RunScore:
    """Score mass closure on the scale and process readings against the generator's ledger."""
    truth = run.truth.get("balance", {}).get("mass_closure")
    if truth is None:
        return None
    scale = run.channels.get(VESSEL_WEIGHT)
    if scale is None or len(scale.times_hours) < 2:
        return Refused("insufficient_observations")
    start, end = scale.times_hours[0], scale.times_hours[-1]
    volume = run.channels.get(VOLUME)
    metrics = ScoringMetrics()
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {
                "vessel_mass": metrics.add("vessel_mass", None, scale, GRAMS_PER_KG),
                "sampled_volume": metrics.add(
                    "cumulative_volume_withdrawn", None, run.channels.get(SAMPLED_VOLUME)
                ),
                "mass_removed": metrics.add(
                    "cumulative_amount_removed",
                    None,
                    Readings((start, end), (0.0, truth["removed_g"])),
                ),
            },
            "solutions": {
                name: metrics.add(
                    "cumulative_mass_delivered", None, run.channels.get(column), GRAMS_PER_KG
                )
                for name, column in (("feed", FEED_DELIVERED), ("base", BASE_DELIVERED))
            },
            "gas": None
            if OUR not in run.channels or CER not in run.channels
            else {
                "form": "rates",
                "oxygen_uptake": metrics.rate(
                    "volumetric_consumption_rate", "oxygen", run.channels[OUR], volume
                ),
                "carbon_dioxide_release": metrics.rate(
                    "volumetric_evolution_rate", "carbon_dioxide", run.channels[CER], volume
                ),
            },
            "calculation": {
                "method": "mass_closure:v1",
                "parameters": {
                    "max_bracket_gap_hours": MAX_BRACKET_GAP_HOURS,
                    "volume_source": "weight_over_density",
                    "tare_g": 0,
                    "density": {"constant": truth["density_g_per_l"], "source": "generator"},
                },
            },
        }
    )
    facts, _ = vessel_facts(run)
    result = evaluate_mass_closure(spec, metrics.inputs(spec), metrics.identities, facts=facts)
    if result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, truth["ratio"])


QUANTITIES: tuple[Quantity, ...] = (
    Quantity("growth_rate_chosen_window", growth_chosen_window),
    Quantity("growth_rate_truth_window", growth_truth_window),
    Quantity("growth_rate_interval_coverage", growth_interval_coverage, coverage=True),
    Quantity("growth_rate_on_amounts", growth_on_amounts),
    Quantity("biomass_yield_on_glucose", biomass_yield),
    Quantity("ethanol_yield_on_glucose", ethanol_yield),
    Quantity("carbon_closure", carbon_closure),
    Quantity("electron_closure", electron_closure),
    Quantity(
        "biomass_yield_ceiling",
        biomass_yield_ceiling,
        ceiling=yield_ceiling_on_glucose(biomass().formula),
    ),
    Quantity(
        "ethanol_yield_ceiling",
        ethanol_yield_ceiling,
        ceiling=yield_ceiling_on_glucose(ETHANOL_FORMULA),
    ),
    Quantity("mass_closure", broth_mass_closure),
)
