"""Paired development draws conditional on the 15-run sheet and first edge loss."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from math import prod, sqrt
from statistics import fmean, stdev
from uuid import UUID

import numpy as np
import scipy

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects_equipment import EquipmentAxis
from app.services.effects.fit import (
    INDEPENDENT_MODEL_VERSION,
    ResponseConstraint,
    Scale,
    StudyEffects,
    StudyUnit,
    fit_study_effects,
    search_equipment_grid,
)
from scripts.study_calibration.__main__ import _git
from scripts.study_calibration.selection import (
    POINTS,
    SEED,
    Forecast,
    Setting,
    confirmation,
    training,
)
from scripts.study_calibration.surfaces import tally
from scripts.study_calibration.tally import CALIBRATION_TEST_LEVEL

FACTORS = tuple("ABC")
MINIMUM = 27
MENU = tuple(product((-0.5, 0, 0.5), repeat=3))
INTERACTIONS = (0, 22, 48)


def quadratic_mean(point) -> float:
    a, b, c = point
    return 30 - 3 * ((a - 0.5) ** 2 + (b + 0.5) ** 2 + (c - 0.5) ** 2)


def _select(index: int) -> tuple[Setting, Forecast] | None:
    readings = training(index)
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip(FACTORS, map(str, point), strict=True)),
            [None if i == 0 else quadratic_mean(point) + readings[i][0]],
            True,
            center=not point.any(),
        )
        for i, point in enumerate(POINTS)
    ]
    fit = fit_study_effects(
        units,
        FACTORS,
        Scale.RAW,
        test_level=CALIBRATION_TEST_LEVEL,
        power=0.8,
        model="full_quadratic",
        declared_numeric=FACTORS,
    )
    if not isinstance(fit, StudyEffects) or fit.predictor is None:
        raise ValueError(f"Expected a quadratic predictor at start {index}, got {fit}")
    limit = AnalysisPlanResponseLimit(response_id=UUID(int=1), lower=MINIMUM)
    grid = search_equipment_grid(
        fit.predictor,
        [ResponseConstraint(fit.predictor, limit)],
        {name: EquipmentAxis(low="-0.5", high="0.5", step="0.5") for name in FACTORS},
        objective=ResponseObjective.MAXIMIZE,
    )
    if grid["pointwise_status"] == "infeasible":
        return None
    if grid["pointwise_status"] != "optimal" or grid["pointwise"] is None:
        raise ValueError(f"Unresolved grid at start {index}: {grid['pointwise_status']}")
    best = grid["pointwise"]["center"]
    setting = tuple(Decimal(best["natural"][name]) for name in FACTORS)
    prediction = fit.predictor.predict(best["coded"])
    one_sided, interval = prediction["one_sided"], prediction["prediction"]
    if one_sided is None or interval is None:
        raise ValueError(f"Missing prediction interval at start {index}")
    return setting, Forecast(prediction["estimate"], one_sided, interval)


@dataclass(frozen=True)
class Confirmation:
    setting: Setting
    forecast: Forecast
    observed: float
    regret: float


def paired_start(index: int) -> dict[int, Confirmation | None]:
    """Select once, then share one fresh error across the three possible truths."""
    choice = _select(index)
    if choice is None:
        return dict.fromkeys(INTERACTIONS)
    setting, forecast = choice
    noise, _ = confirmation(index, setting)
    point = tuple(map(float, setting))
    results = {}
    for interaction in INTERACTIONS:
        truth = {p: quadratic_mean(p) + interaction * prod(p) for p in MENU}
        mean = truth[point]
        regret = max(truth.values()) - mean
        results[interaction] = Confirmation(setting, forecast, mean + noise, regret)
    return results


def score(result: Confirmation | None) -> dict[str, bool | None]:
    """Count failures across starts and score saved bounds only on confirmations."""
    accepted = result is not None
    failure = lower = inside = None
    if result is not None:
        failure = result.observed < MINIMUM
        lower = result.observed >= result.forecast.one_sided[0]
        low, high = result.forecast.interval
        inside = low <= result.observed <= high
    return {
        "abstained": not accepted,
        "accepted": accepted,
        "false_acceptance": failure is True,
        "failure_given_acceptance": failure,
        "lower_coverage": lower,
        "two_sided_coverage": inside,
    }


def summarize(results: Sequence[Confirmation | None]):
    """Report rates, regret among accepted settings and slots used across starts."""
    if not results:
        raise ValueError("The grid simulation requires at least one start")
    regrets = [r.regret for r in results if r is not None]
    n = len(regrets)
    return {
        "rates": tally([{"outcomes": score(r)} for r in results]),
        "regret": {
            "tested": n,
            "mean": fmean(regrets) if n else None,
            "mc_se": stdev(regrets) / sqrt(n) if n > 1 else None,
        },
        "slots_spent": len(POINTS) * len(results) + n,
    }


if __name__ == "__main__":
    starts = [paired_start(i) for i in range(256)]
    report = {
        "commit": _git("rev-parse", "HEAD"),
        "dirty": bool(_git("status", "--porcelain")),
        "study_model_version": INDEPENDENT_MODEL_VERSION,
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "scope": "Unblinded development on the 15-run Box–Behnken sheet with first edge missing",
        "seed": SEED,
        "minimum": MINIMUM,
        "starts": len(starts),
        "capacity_per_start": len(POINTS) + 1,
        "by_abc_coefficient": {str(k): summarize([s[k] for s in starts]) for k in INTERACTIONS},
    }
    print(canonical_bytes(report, ASCII_COMPACT_FINITE).decode())
