"""Paired operating characteristics of Effects fits and live one-run confirmations."""

import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
from math import exp, sqrt
from typing import Literal
from uuid import UUID

import numpy as np
import scipy

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit, EffectsModel
from app.schemas.prepared_study import PreparedEvidence
from app.schemas.retained_inputs import ScalarCensoringBounds
from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_equipment import EquipmentAxis
from app.services.effects.fit import (
    INDEPENDENT_MODEL_VERSION,
    Scale,
    named_prediction,
    search_equipment_grid,
)
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from scripts.effects_reference.designs import composite, factorial
from scripts.study_calibration.__main__ import Record, _git
from scripts.study_calibration.surfaces import _covers, tally
from tests.prepared_study_fixtures import EFFECTS_PLAN, _response, _run, _scale, _study

SEED = 20261226
LOD, ULOQ = 8.85, 11.15
GRID = composite(2, 1, 4).astype(int)
CORNERS = np.vstack((factorial(2), factorial(2), np.zeros((4, 2), dtype=int)))
FACTORS = (
    ActiveFactor(UUID(int=1), "A", 1, "numeric"),
    ActiveFactor(UUID(int=2), "B", 1, "numeric"),
)
RESPONSE = _response("Response")
AUTHOR = _scale(Scale.LOG).origin


@dataclass(frozen=True)
class Trial:
    points: np.ndarray
    values: np.ndarray
    observed: float
    target: float = 10.0
    minimum: float = 9.0
    setting: tuple[int, int] | None = (1, 1)
    model: EffectsModel = "full_quadratic"
    scale: Scale = Scale.RAW
    censor: Literal["left", "right"] | None = None


def trials(index: int) -> dict[str, Trial]:
    """Pair arms on training errors and an independent, shared confirmation error."""
    train, future = (
        np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(index, i))) for i in (0, 1)
    )
    z, fresh = train.standard_normal(len(GRID)), future.standard_normal()
    flat = Trial(GRID, 10 + z, 10 + fresh)
    sigma = 0.3
    multiplicative = Trial(
        GRID,
        10 * 2.0 ** GRID[:, 0] * np.exp(sigma * z),
        20 * exp(sigma * fresh),
        target=20 * exp(sigma**2 / 2),
        minimum=15,
    )
    a = CORNERS[:, 0]
    linear = Trial(CORNERS, 10 + a + z, 10 + fresh, setting=(0, 0), model="main_effects")
    cases = {
        "fixed": flat,
        "selected": replace(flat, setting=None),
        "raw": multiplicative,
        "log": replace(multiplicative, target=20, scale=Scale.LOG),
        "left": replace(flat, censor="left"),
        "right": replace(flat, censor="right"),
        "linear": linear,
        "curved": replace(linear, values=linear.values + 1.25 * a**2),
        "student": replace(
            linear,
            values=10 + a + sqrt(2 / 3) * train.standard_t(6, len(a)),
            observed=10 + sqrt(2 / 3) * future.standard_t(6),
        ),
    }
    a, b = GRID.T
    for step in (1, 0.1, 0.01, 0):
        points = np.column_stack((a, a + step * b))
        cases[f"step_{step}"] = replace(flat, points=points, setting=(0, 0))
    return cases


def _row(index, point, value, censor, *, validation=False):
    left = censor == "left" and value < LOD
    right = censor == "right" and value > ULOQ
    run = _run(
        {RESPONSE.id: None if left or right else float(value)},
        {f.id: str(x) for f, x in zip(FACTORS, point, strict=True)},
        id=UUID(int=100 + index),
        block_label=None,
        design_role="validation" if validation else "factorial" if any(point) else "center_point",
    )
    if left or right:
        evidence = PreparedEvidence.model_construct(
            output_unit=None,
            resolver_exclusions={"result_censored": 1},
            censoring_bounds=ScalarCensoringBounds(
                left_count=int(left),
                largest_left_limit=LOD if left else None,
                right_count=int(right),
                smallest_right_limit=ULOQ if right else None,
            ),
        )
        cell = run.cells[0].model_copy(update={"evidence": evidence})
        return run.model_copy(update={"cells": [cell]})
    return run


def measure(case: Trial):
    """Score supported predictions, preserving missing comparisons and refusal reasons."""
    rows = [
        _row(i, p, y, case.censor)
        for i, (p, y) in enumerate(zip(case.points, case.values, strict=True))
    ]
    limit = AnalysisPlanResponseLimit(response_id=RESPONSE.id, lower=case.minimum)
    plan = replace(
        EFFECTS_PLAN,
        model=case.model,
        factor_codings={f.id: ("number", AUTHOR) for f in FACTORS},
        response_limits={RESPONSE.id: limit},
    )

    def read():
        result, predictors, _ = study_effects(
            _study([RESPONSE], rows),
            FACTORS,
            {RESPONSE.id: _scale(case.scale)},
            plan,
            purpose="prediction",
        )
        return result.responses[0], predictors.get(RESPONSE.id)

    setting = case.setting
    frozen = None
    if setting is None:
        _, surface = read()
        if surface is None:
            raise ValueError("Missing selection surface")
        grid = search_equipment_grid(
            surface,
            [],
            {f.name: EquipmentAxis(low="-1", high="1", step="1") for f in FACTORS},
            objective=ResponseObjective.MAXIMIZE,
        )
        if grid["pointwise_status"] != "optimal" or grid["pointwise"] is None:
            raise ValueError(f"Unresolved grid: {grid['pointwise_status']}")
        best = grid["pointwise"]["center"]
        setting = (int(best["natural"]["A"]), int(best["natural"]["B"]))
        frozen = surface.predict(best["coded"])

    rows.append(_row(len(rows), setting, case.observed, case.censor, validation=True))
    response, predictor = read()
    outcomes = {
        "withheld": response.withheld == "censored_response",
        "refused": response.refusal is not None and response.refusal.reason == "rank_deficient",
        "unknown": None,
        "type_i": None,
        "confidence": None,
        "prediction": None,
        "latent_prediction": None,
        "latent_pass": None,
        "confirmation_pass": None,
        "lack_of_fit": None,
        "curvature": None,
        "outlier": None,
        "level_sensitive": None,
        "warning": None,
        "quiet_confidence": None,
        "quiet_prediction": None,
    }
    record = {
        "outcomes": outcomes,
        "censored_rows": response.exclusions.get("censored_response", 0),
        "condition": None,
        "setting": setting,
        "training_rows": len(case.values),
        "offset_support": None,
    }
    if outcomes["withheld"] or outcomes["refused"]:
        return record
    fit = response.fit
    if not isinstance(fit, EffectsFit) or predictor is None:
        raise ValueError(f"Unexpected Effects outcome: {response.refusal or response.withheld}")
    [b] = [term for term in fit.terms if term.factors == ["B"]]
    [group] = fit.confirmations
    [run] = group.runs
    [verdict] = run.limits
    forecast = predictor.predict(group.coded)
    if frozen is not None and forecast != frozen:
        raise ValueError("The selected forecast changed after confirmation")
    if forecast["support"]["status"] != "tested" or group.reason not in (None, "censored_result"):
        raise ValueError(f"Unexpected confirmation: {group}")
    x = predictor.fit.x
    record["condition"] = float(np.linalg.cond(x / np.linalg.norm(x, axis=0)))
    offset = named_prediction(
        response,
        predictor,
        limit,
        {f.name: f.id for f in FACTORS},
        [f"{FACTORS[0].id}:0", f"{FACTORS[1].id}:0.1"],
        None,
    )
    if offset.prediction is None:
        raise ValueError(f"Missing offset prediction: {offset.reason}")
    record["offset_support"] = offset.prediction.support.status
    outlier = fit.outlier_test.kind == "tested" and fit.outlier_test.flagged
    sensitive = bool(fit.residual_level_sensitive or any(t.level_sensitive for t in fit.terms))
    warned = bool(fit.warnings) or outlier or sensitive
    covered = _covers(forecast["confidence"], case.target)
    outcomes.update(
        unknown=verdict.verdict == "unknown",
        type_i=b.resolved,
        confidence=covered,
        prediction=group.inside,
        latent_prediction=_covers(forecast["prediction"], case.observed),
        latent_pass=case.observed >= case.minimum,
        confirmation_pass=None if verdict.verdict == "unknown" else verdict.verdict == "pass",
        lack_of_fit="lack_of_fit_resolved" in fit.warnings,
        curvature="curvature_resolved" in fit.warnings
        if fit.fit_checks.curvature.p_value is not None
        else None,
        outlier=outlier,
        level_sensitive=sensitive,
        warning=warned,
        quiet_confidence=None if warned else covered,
        quiet_prediction=None if warned else group.inside,
    )
    return record


def summarize(rows: list[Record]):
    """Report design properties and conditional rates for one arm."""
    fitted = next((r for r in rows if r["condition"] is not None), None)
    rates = tally(rows)
    passes = rates["confirmation_pass"]
    passes.update(
        failed=passes["tested"] - passes["count"],
        unknown=rates["unknown"]["count"],
        withheld=rates["withheld"]["count"],
        refused=rates["refused"]["count"],
    )
    return {
        "condition": fitted["condition"] if fitted is not None else None,
        "offset_support": fitted["offset_support"] if fitted is not None else None,
        "censored_rows": sum(r["censored_rows"] for r in rows),
        "training_rows": sum(r["training_rows"] for r in rows),
        "rates": rates,
    }


def simulate(starts: int):
    """Return per-arm counts and Wilson intervals, conditional on each available verdict."""
    if starts < 1:
        raise ValueError("Expected at least one start")
    records = defaultdict(list)
    for index in range(starts):
        for name, case in trials(index).items():
            records[name].append(measure(case))
    return {name: summarize(rows) for name, rows in records.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--starts", type=int, default=2048)
    args = parser.parse_args()
    report = {
        "commit": _git("rev-parse", "HEAD"),
        "dirty": bool(_git("status", "--porcelain")),
        "study_model_version": INDEPENDENT_MODEL_VERSION,
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "seed": SEED,
        "starts": args.starts,
        "regimes": simulate(args.starts),
    }
    print(canonical_bytes(report, ASCII_COMPACT_FINITE).decode())
