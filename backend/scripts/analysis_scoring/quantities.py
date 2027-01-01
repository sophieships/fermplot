"""The scored quantities: what the product computes for one run and what it is compared with.

Each quantity is one function from a run to a measured value, an interval, a refusal, or
``None`` when the run has nothing to score for it. Adding a quantity is one function, one
entry in ``QUANTITIES`` and, for a relative-error or coverage quantity, its limits in
``tolerances.json``.
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from uuid import UUID

from app.core.composition import Formula, yield_ceiling_g_per_g
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.run_solutions import RunSolutionDeclare
from app.schemas.run_volumes import (
    DensityFromConstant,
    EvaporationFromSeries,
    RunVolumeSourceDeclare,
)
from app.schemas.scientific_specs import (
    AllWindow,
    IntervalWindow,
    RateCalculation,
    RateParameters,
    ScalarSpecInput,
    ScientificSpecV1,
    SpecOutput,
    SpecSelection,
)
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.balance.kernel import Series
from app.services.balance.run_facts import SolutionFacts
from app.services.scientific_methods import Outcome, ScalarResult, evaluate
from app.services.solution_strengths import Strengths
from scripts.analysis_scoring.amounts import (
    evaluate_run_balance,
    growth_on_amounts,
    growth_on_amounts_interval_coverage,
    net_formation,
    withdrawal_input,
)
from scripts.analysis_scoring.closures import (
    ETHANOL_FORMULA,
    GLUCOSE_FORMULA,
    ClosureSpec,
    Element,
)
from scripts.analysis_scoring.columns import (
    BASE_DELIVERED,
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
    biomass_readings,
    run_input,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import (
    CorpusRun,
    Readings,
    growth_truth,
    ledger_net_formed_g,
    truth_window,
)
from scripts.analysis_scoring.growth_suggestion import SuggestionPoint, suggest_growth
from scripts.analysis_scoring.productivity import score_productivity
from scripts.analysis_scoring.results import Measured, Quantity, Refused, RunScore, rate_coverage
from scripts.analysis_scoring.specific_rates import score_cho_qp, score_specific_rate
from scripts.synth_data.observations import observation_aliases
from scripts.synth_data.organisms.balance import POOL_COLUMNS, expected_closure
from scripts.synth_data.organisms.chemistry import biomass
from scripts.synth_data.productivity import PRODUCT_ASSAYS
from scripts.synth_data.studies.definitions import STUDIES

_SERIES_BASIS = SpecOutput(unit_id=SERIES)
_DEMO_YIELD_STUDIES = frozenset(
    study.key
    for study in STUDIES
    if any(response.method == "yield:v1" for response in study.responses)
)


def growth_chosen_window(run: CorpusRun) -> RunScore:
    """The product's suggested growth rate on the run's biomass, against ``mu_max_fit_1_per_h``."""
    mu = growth_truth(run)
    if mu is None:
        return None
    readings = biomass_readings(run)
    if readings is None:
        return Refused("no_biomass_metric")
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


def _rate_v1(readings: Readings | None, start: float, end: float) -> ScalarResult:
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
    truth = truth_window(run)
    if truth is None:
        return None
    mu, start, end = truth
    return mu, _rate_v1(biomass_readings(run), start, end)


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
    return rate_coverage(result, mu)


def _assayed_yield(
    run: CorpusRun, formed: Readings | None, consumed: str, delivered: str | None
) -> Measured | Refused:
    inputs = withdrawal_input(run)
    inputs["formed_concentration"] = run_input(formed)
    inputs["consumed_concentration"] = run_input(run.channels.get(consumed))
    if delivered is not None and delivered in run.channels:
        inputs["consumed_delivered"] = run_input(run.channels[delivered], GRAMS_PER_KG)
    result = evaluate_run_balance(run, "yield:v1", inputs, AllWindow(kind="all"))
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value)


def _product_yield(run: CorpusRun, formed: str, substrate: str) -> RunScore:
    truth = run.truth.get("balance", {}).get("product_yield", {}).get("value_g_per_g")
    if not isinstance(truth, (int, float)) or truth == 0:
        return None
    (consumed, *_), delivered = POOL_COLUMNS[substrate]
    result = _assayed_yield(run, run.channels.get(formed), consumed, delivered)
    return result if isinstance(result, Refused) else Measured(result.value, float(truth))


def ethanol_yield(run: CorpusRun) -> RunScore:
    """Ethanol on glucose against the clean balance over the shared assay span."""
    if run.model_key != "yeast_ethanol":
        return None
    return _product_yield(run, ETHANOL, "glucose")


def demo_product_yield(run: CorpusRun) -> RunScore:
    """Score product yield on runs in demo studies that declare ``yield:v1``."""
    if _DEMO_YIELD_STUDIES.isdisjoint(run.truth.get("tags", ())):
        return None
    substrate = "methanol" if run.model_key == "pichia_methanol" else "glucose"
    return _product_yield(run, PRODUCT_ASSAYS[run.model_key].column, substrate)


def yield_ceiling_on_glucose(product: Formula) -> float:
    """Return the most grams of ``product`` a gram of glucose gives by the electron balance."""
    ceiling = yield_ceiling_g_per_g(product, GLUCOSE_FORMULA)
    assert ceiling is not None, "a scored product is reduced and has a formula"
    return ceiling


def _formed_on_glucose(run: CorpusRun, formed: str) -> RunScore:
    if formed not in run.channels or GLUCOSE not in run.channels:
        return None
    return _assayed_yield(run, run.channels[formed], GLUCOSE, GLUCOSE_DELIVERED)


def ethanol_yield_ceiling(run: CorpusRun) -> RunScore:
    """Ethanol on glucose over the run, for every run with ethanol and glucose channels."""
    return _formed_on_glucose(run, ETHANOL)


def biomass_yield_ceiling(run: CorpusRun) -> RunScore:
    """Dry cell weight on glucose over the run, for every run with both channels."""
    return _formed_on_glucose(run, DRY_CELL_WEIGHT)


def biomass_yield(run: CorpusRun) -> RunScore:
    """Dry cell weight on glucose over the run, against the generator's ledger of both pools."""
    formed = ledger_net_formed_g(run, "biomass")
    glucose = ledger_net_formed_g(run, "glucose")
    if formed is None or glucose is None or DRY_CELL_WEIGHT not in run.channels:
        return None
    result = _assayed_yield(run, biomass_readings(run), GLUCOSE, GLUCOSE_DELIVERED)
    return result if isinstance(result, Refused) else Measured(result.value, formed / -glucose)


def _closure(run: CorpusRun, element: Element) -> RunScore:
    truth = run.truth.get("balance", {}).get("element_closure", {})
    if truth.get(element) is None:
        return None
    spec = ClosureSpec(run, element)
    aliases = observation_aliases(run.model_key)
    columns = spec.columns | {alias for alias, assay in aliases.items() if assay in spec.columns}
    reference = expected_closure(truth, columns)[element]["expected"]["closure"]
    if reference is None or reference == 0:
        return None
    result = spec.evaluate()
    if result.outcome is not Outcome.VALUE or result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, reference)


def carbon_closure(run: CorpusRun) -> RunScore:
    """``closure:v1`` of carbon over the run, against the truth for the same columns."""
    return _closure(run, "carbon")


def electron_closure(run: CorpusRun) -> RunScore:
    """``closure:v1`` of electrons over the run, against the truth for the same columns."""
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
                "sampled_volume": metrics.add(
                    "cumulative_volume_withdrawn", None, run.channels.get(SAMPLED_VOLUME)
                ),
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
                "parameters": {"max_bracket_gap_hours": MAX_BRACKET_GAP_HOURS},
            },
        }
    )
    scale_id, evaporation_id, feed_id, base_id = (UUID(int=n) for n in range(1, 5))
    density = DensityFromConstant(
        form="constant", g_per_l=truth["density_g_per_l"], source="generator"
    )
    channels = {
        scale_id: Series(scale.times_hours, [value * GRAMS_PER_KG for value in scale.values]),
        evaporation_id: Series((start, end), (0.0, truth["removed_g"])),
    }
    solutions = []
    for name, column, metric in (
        ("feed", FEED_DELIVERED, feed_id),
        ("base", BASE_DELIVERED, base_id),
    ):
        if readings := run.channels.get(column):
            channels[metric] = Series(
                readings.times_hours, [value * GRAMS_PER_KG for value in readings.values]
            )
        solutions.append(
            SolutionFacts(
                metric,
                RunSolutionDeclare(name=name, channel_metric_id=metric, lines=[]),
                Strengths({}, {}, None, (), {}),
                "cumulative_mass_delivered",
            )
        )
    facts, _ = vessel_facts(run)
    facts = replace(
        facts,
        volume=RunVolumeSourceDeclare(
            source="weight_over_density",
            metric_id=scale_id,
            broth_mass_tared=True,
            density=density,
            evaporation=EvaporationFromSeries(form="series", metric_id=evaporation_id),
        ),
        solutions=tuple(solutions),
    )
    result = evaluate_balance_spec(
        spec, metrics.inputs(spec), metrics.identities, {}, facts=facts, channels=channels
    )
    if result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, truth["ratio"])


QUANTITIES: tuple[Quantity, ...] = (
    Quantity("growth_rate_chosen_window", growth_chosen_window),
    Quantity("growth_rate_truth_window", growth_truth_window),
    Quantity("growth_rate_interval_coverage", growth_interval_coverage, coverage=True),
    Quantity("growth_rate_on_amounts", growth_on_amounts),
    Quantity(
        "growth_rate_on_amounts_interval_coverage",
        growth_on_amounts_interval_coverage,
        coverage=True,
    ),
    Quantity("net_formation", net_formation),
    Quantity("specific_rate", partial(score_specific_rate, method="specific_rate:v1")),
    Quantity("mean_specific_rate", partial(score_specific_rate, method="mean_specific_rate:v1")),
    Quantity("cho_qp", score_cho_qp),
    Quantity("volumetric_productivity", partial(score_productivity, variant="final_pre_harvest")),
    Quantity(
        "volumetric_productivity_culture_average",
        partial(score_productivity, variant="culture_average"),
    ),
    Quantity("biomass_yield_on_glucose", biomass_yield),
    Quantity("ethanol_yield_on_glucose", ethanol_yield),
    Quantity("demo_product_yield", demo_product_yield),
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
