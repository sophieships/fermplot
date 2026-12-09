"""Score specific rates against cumulative formation and exposure from the clean run."""

import numpy as np

from app.core.quantity_kinds import CELL_DENSITY_ROOT
from app.schemas.balance_specs import (
    BalanceRole,
    BalanceSelection,
    ScientificSpecV2,
    SpecificRateCalculation,
    SpecificRateMethodName,
    SpecificRateParameters,
)
from app.schemas.scientific_specs import AllWindow, IntervalWindow, SpecInput
from app.services.balance.evaluator import BalanceResult, evaluate_balance_spec
from scripts.analysis_scoring.columns import (
    DRY_CELL_WEIGHT,
    ETHANOL,
    GLUCOSE,
    GLUCOSE_DELIVERED,
    GRAMS_PER_KG,
    MAX_BRACKET_GAP_HOURS,
    SAMPLED_VOLUME,
    VIABLE_CELL_DENSITY,
    ScoringMetrics,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings
from scripts.analysis_scoring.results import Measured, Refused, RunScore
from scripts.synth_data.observations import PRODUCT


def score_specific_rate(run: CorpusRun, *, method: SpecificRateMethodName) -> RunScore:
    """Compare a product rate over the common assay span with the matching clean rate."""
    pool, column = "biomass", DRY_CELL_WEIGHT
    if run.model_key.startswith("ecoli_"):
        pool, column = "glucose", GLUCOSE
    elif run.model_key == "yeast_ethanol":
        pool, column = "ethanol", ETHANOL
    truth = run.truth.get("balance", {}).get("specific_rates", {}).get(pool)
    if truth is None:
        return None

    species = run.channels.get(column)
    biomass = run.channels.get(DRY_CELL_WEIGHT)
    window: AllWindow | IntervalWindow = AllWindow()
    if run.model_key == "bacillus_secreted" and biomass is not None:
        feed_start = next(
            (
                event["time_hours"]
                for event in run.truth.get("events", ())
                if event["event_type"] == "feed_start"
            ),
            None,
        )
        if feed_start is None:
            return Refused("feed_start_event_missing")
        fed_times = [time for time in biomass.times_hours if time >= feed_start]
        if len(fed_times) < 2:
            return Refused("insufficient_observations")
        window = IntervalWindow(kind="interval", start_hours=fed_times[0], end_hours=fed_times[-1])
    consumed = pool == "glucose"
    result = _evaluate_rate(run, method, pool, species, biomass, window)
    if result.value is None:
        return Refused(str(result.reason))

    assert species is not None and biomass is not None
    start = max(species.times_hours[0], biomass.times_hours[0])
    end = min(species.times_hours[-1], biomass.times_hours[-1])
    if isinstance(window, IntervalWindow):
        start, end = window.start_hours, window.end_hours
    times = (
        [t for t in species.times_hours if start <= t <= end]
        if method == "specific_rate:v1"
        else [start, end]
    )
    paired_values = zip(truth["biomass_exposure_g_h"], truth["net_formation_g"], strict=True)
    pairs = dict(zip(truth["times_h"], paired_values, strict=True))
    try:
        exposure, formation = zip(*(pairs[t] for t in times), strict=True)
    except KeyError as error:
        raise ValueError(f"{pool} specific-rate truth has no pair at {error.args[0]} h") from None
    if method == "specific_rate:v1":
        reference = float(np.polynomial.polynomial.polyfit(exposure, formation, 1)[1])
    else:
        reference = (formation[-1] - formation[0]) / (exposure[-1] - exposure[0])
    if reference == 0:
        return None
    return Measured(result.value, -reference if consumed else reference)


def score_cho_qp(run: CorpusRun) -> RunScore:
    """Compare mean CHO productivity with the generator's clean qP."""
    if run.model_key != "cho_fed_batch":
        return None
    result = _evaluate_rate(
        run,
        "mean_specific_rate:v1",
        "product",
        run.channels.get(PRODUCT),
        run.channels.get(VIABLE_CELL_DENSITY),
        AllWindow(),
        cell_density=True,
    )
    if result.value is None:
        return Refused(str(result.reason))
    truth = run.truth.get("balance", {}).get("cho_qp")
    if truth is None:
        return Refused("cho_qp_truth_missing")
    if (result.actual_start_hours, result.actual_end_hours) != (
        truth["start_hours"],
        truth["end_hours"],
    ):
        return Refused("cho_qp_truth_window_mismatch")
    return Measured(result.value, truth["mean_qp_pg_per_cell_day"])


def _evaluate_rate(
    run: CorpusRun,
    method: SpecificRateMethodName,
    pool: str,
    species: Readings | None,
    biomass: Readings | None,
    window: AllWindow | IntervalWindow,
    *,
    cell_density: bool = False,
) -> BalanceResult:
    metrics = ScoringMetrics()
    inputs: dict[BalanceRole, SpecInput] = {
        "species": metrics.add("concentration", pool, species),
        "biomass": metrics.add(
            "concentration",
            "viable_cells" if cell_density else "biomass",
            biomass,
            canonical_symbol=CELL_DENSITY_ROOT if cell_density else None,
        ),
    }
    if SAMPLED_VOLUME in run.channels:
        inputs["sampled_volume"] = metrics.add(
            "cumulative_volume_withdrawn", None, run.channels[SAMPLED_VOLUME]
        )
    consumed = pool == "glucose"
    if consumed and GLUCOSE_DELIVERED in run.channels:
        inputs["delivered"] = metrics.add(
            "cumulative_mass_delivered", pool, run.channels[GLUCOSE_DELIVERED], GRAMS_PER_KG
        )
    spec = ScientificSpecV2(
        schema_version=2,
        inputs=inputs,
        selection=BalanceSelection(window=window),
        calculation=SpecificRateCalculation(
            method=method,
            parameters=SpecificRateParameters(
                max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS,
                direction="consumption" if consumed else "formation",
            ),
        ),
    )
    facts, channels = vessel_facts(run)
    return evaluate_balance_spec(
        spec, metrics.inputs(spec), metrics.identities, {}, facts=facts, channels=channels
    )
