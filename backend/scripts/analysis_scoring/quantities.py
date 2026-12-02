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

from app.schemas.balance_specs import (
    BalanceCalculation,
    BalanceMethodName,
    BalanceParameters,
    BalanceRole,
    BalanceSelection,
    MetricIdentity,
    ScientificSpecV2,
    spec_inputs,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.retained_inputs import RetainedRateFit, RetainedScalarResult
from app.schemas.scientific_specs import (
    AllWindow,
    IntervalWindow,
    RateCalculation,
    RateParameters,
    ScientificSpecV1,
    SpecInput,
    SpecOutput,
    SpecSelection,
)
from app.services.growth_suggestion import SuggestionPoint, suggest_growth
from app.services.scientific_balance import BalanceResult, evaluate_balance
from app.services.scientific_methods import (
    Observation,
    Outcome,
    ResolvedAcquisition,
    RunEvaluationInput,
    ScalarResult,
    evaluate,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings

DRY_CELL_WEIGHT = "Dry Cell Weight (g/L)"
BIOMASS_COLUMNS = (DRY_CELL_WEIGHT, "Viable Cell Density (10^6 cells/mL)")
GLUCOSE = "Glucose (g/L)"
ETHANOL = "Ethanol (g/L)"
VOLUME = "Vessel Volume (L)"
SAMPLED_VOLUME = "Sampled Volume (L)"
GLUCOSE_DELIVERED = "Glucose Delivered (kg)"
VESSEL_WEIGHT = "Vessel Weight (kg)"
FEED_DELIVERED = "Feed Delivered (kg)"
BASE_DELIVERED = "Base Weight (kg)"
OXYGEN_RATE = "OUR (mmol/L*hr)"
CARBON_DIOXIDE_RATE = "CER (mmol/L*hr)"
GRAMS_PER_KG = 1000.0
MAX_BRACKET_GAP_HOURS = 0.5
ETHANOL_G_PER_MOL = 46.069
GLUCOSE_G_PER_MOL = 180.156
ETHANOL_ON_GLUCOSE_CEILING = 2 * ETHANOL_G_PER_MOL / GLUCOSE_G_PER_MOL

_SERIES = UUID(int=0)
_SERIES_BASIS = SpecOutput(unit_id=_SERIES)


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


def _observations(readings: Readings, scale: float = 1.0) -> list[Observation]:
    return [
        Observation(
            origin_id=str(index),
            acquisition_id=_SERIES,
            quality="good",
            value=value * scale,
            time_hours=time,
        )
        for index, (time, value) in enumerate(
            zip(readings.times_hours, readings.values, strict=True)
        )
    ]


def _run_input(readings: Readings | None, scale: float = 1.0) -> RunEvaluationInput:
    return RunEvaluationInput(
        run_id=_SERIES,
        acquisition=ResolvedAcquisition(_SERIES),
        values_unit_id=_SERIES,
        observations=[] if readings is None else _observations(readings, scale),
    )


def _balance(
    method: BalanceMethodName,
    inputs: dict[BalanceRole, RunEvaluationInput],
    window: AllWindow | IntervalWindow,
) -> BalanceResult:
    spec = ScientificSpecV2(
        schema_version=2,
        inputs={role: SpecInput(metric_id=_SERIES, source_kind="measurements") for role in inputs},
        selection=BalanceSelection(window=window),
        calculation=BalanceCalculation(
            method=method,
            parameters=BalanceParameters(max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS),
        ),
    )
    return evaluate_balance(spec, inputs)


def _vessel(run: CorpusRun) -> dict[BalanceRole, RunEvaluationInput]:
    inputs: dict[BalanceRole, RunEvaluationInput] = {"volume": _run_input(run.channels.get(VOLUME))}
    if SAMPLED_VOLUME in run.channels:
        inputs["sampled_volume"] = _run_input(run.channels[SAMPLED_VOLUME])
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
        input=SpecInput(metric_id=_SERIES, source_kind="measurements"),
        selection=SpecSelection(
            window=IntervalWindow(kind="interval", start_hours=start, end_hours=end)
        ),
        calculation=RateCalculation(
            method="rate:v1",
            parameters=RateParameters(fit="log_linear", input_basis=_SERIES_BASIS),
        ),
        output=_SERIES_BASIS,
    )
    return evaluate(spec, _run_input(readings))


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
        "growth_rate_on_amounts:v1",
        _vessel(run) | {"concentration": _run_input(None if biomass is None else biomass[1])},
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
        "formed_concentration": _run_input(formed),
        "consumed_concentration": _run_input(run.channels.get(GLUCOSE)),
    }
    if GLUCOSE_DELIVERED in run.channels:
        inputs["consumed_delivered"] = _run_input(run.channels[GLUCOSE_DELIVERED], GRAMS_PER_KG)
    result = _balance("yield:v1", inputs, AllWindow(kind="all"))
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


def ethanol_yield_ceiling(run: CorpusRun) -> RunScore:
    """Ethanol on glucose over the run, for every run with an ethanol channel."""
    if ETHANOL not in run.channels:
        return None
    return _yield_on_glucose(run, run.channels[ETHANOL])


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


def broth_mass_closure(run: CorpusRun) -> RunScore:
    """Score mass closure on the scale and process readings against the generator's ledger."""
    truth = run.truth.get("balance", {}).get("mass_closure")
    if truth is None:
        return None
    scale = run.channels.get(VESSEL_WEIGHT)
    if scale is None or len(scale.times_hours) < 2:
        return Refused("insufficient_observations")
    start, end = scale.times_hours[0], scale.times_hours[-1]
    roles = {
        "vessel_mass": (MetricIdentity("vessel_mass", None), _run_input(scale, GRAMS_PER_KG)),
        "sampled_volume": (
            MetricIdentity("cumulative_volume_withdrawn", None),
            _run_input(run.channels.get(SAMPLED_VOLUME)),
        ),
        "mass_removed": (
            MetricIdentity("cumulative_amount_removed", None),
            _run_input(Readings((start, end), (0.0, truth["removed_g"]))),
        ),
    }
    sources = roles | {
        f"solutions.{name}": (
            MetricIdentity("cumulative_mass_delivered", None),
            _run_input(run.channels.get(column), GRAMS_PER_KG),
        )
        for name, column in (("feed", FEED_DELIVERED), ("base", BASE_DELIVERED))
    }
    sources |= {
        "gas.oxygen_uptake.rate": (
            MetricIdentity("volumetric_consumption_rate", "oxygen"),
            _run_input(run.channels.get(OXYGEN_RATE), 0.001),
        ),
        "gas.carbon_dioxide_release.rate": (
            MetricIdentity("volumetric_evolution_rate", "carbon_dioxide"),
            _run_input(run.channels.get(CARBON_DIOXIDE_RATE), 0.001),
        ),
        "gas.oxygen_uptake.divided_by": (
            MetricIdentity("volume", None),
            _run_input(run.channels.get(VOLUME)),
        ),
        "gas.carbon_dioxide_release.divided_by": (
            MetricIdentity("volume", None),
            _run_input(run.channels.get(VOLUME)),
        ),
    }
    references = {
        key: SpecInput(metric_id=UUID(int=index), source_kind="measurements")
        for index, key in enumerate(sources, start=1)
    }
    spec = ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {key: references[key] for key in roles},
            "solutions": {name: references[f"solutions.{name}"] for name in ("feed", "base")},
            "gas": {"form": "rates"}
            | {
                name: {
                    "rate": references[f"gas.{name}.rate"],
                    "divided_by": references[f"gas.{name}.divided_by"],
                    "sign": "as_named",
                }
                for name in ("oxygen_uptake", "carbon_dioxide_release")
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
    result = evaluate_balance(
        spec,
        {key: source[1] for key, source in sources.items()},
        identities={given.metric_id: sources[key][0] for key, given in spec_inputs(spec).items()},
    )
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
    Quantity("ethanol_yield_ceiling", ethanol_yield_ceiling, ceiling=ETHANOL_ON_GLUCOSE_CEILING),
    Quantity("mass_closure", broth_mass_closure),
)
