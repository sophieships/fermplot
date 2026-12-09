"""Calibrate Effects fit checks and intervals on factorial and composite designs."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import numpy as np
import scipy
from scipy.stats import binomtest

from app.core.digests import ASCII_COMPACT_FINITE, ASCII_SPACED, canonical_bytes, canonical_digest
from app.services.study_effects import (
    STUDY_MODEL_VERSION,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    fit_effects_design,
)
from app.services.study_effects_matrix import Refusal
from app.services.study_effects_ols import EffectsOLS
from scripts.effects_reference.datasets import _data
from scripts.effects_reference.designs import Design, composite, factorial
from scripts.effects_reference.predictions import intervals
from scripts.study_calibration.__main__ import Checkpoint, Record, _git
from scripts.study_calibration.design import SLOTS, Stream, seed_base
from scripts.study_calibration.tally import CALIBRATION_TEST_LEVEL

DEFAULT_BASE_SEED = 2_207_000_000
NOISE_SD = 0.25
PEAK_RESPONSE = 5.0
DETECTABLE_POWER = 0.80


@dataclass(frozen=True)
class Surface:
    """One design, its noiseless run and probe means, and an optional departure."""

    reference: Design
    selection: StudyEffectsDesign
    coding_scale: np.ndarray
    run_means: np.ndarray
    probes: np.ndarray
    probe_means: np.ndarray
    maximum: tuple[float, ...] | None
    departure: np.ndarray | None


def _truth(points: np.ndarray, maximum: tuple[float, ...] | None) -> np.ndarray:
    if maximum is not None:
        return PEAK_RESPONSE - 0.125 * np.square(points - maximum).sum(axis=1)
    x, y, z = points.T
    return 5.71 + 0.43 * x - 0.27 * y + 0.19 * z + 0.31 * x * y


def _surface(
    rows: np.ndarray,
    maximum: tuple[float, ...] | None = None,
    departure: tuple[float, int] | None = None,
) -> Surface:
    terms = "two_factor" if maximum is None else "quadratic"
    reference_model = {"terms": terms}
    inputs, _ = _data(rows, {"intercept": 0.0}, 0, 0.0, models={terms: reference_model})
    inputs.update(test_level=CALIBRATION_TEST_LEVEL, power=DETECTABLE_POWER)
    reference = Design(inputs, reference_model)
    factors = tuple(reference.factors)
    units = [
        StudyUnit(
            row["id"],
            None,
            dict(zip(factors, row["levels"], strict=True)),
            (),
            True,
            center=bool(center),
        )
        for row, center in zip(inputs["units"], reference.centers, strict=True)
    ]
    selection = StudyEffectsDesign(
        units,
        factors,
        "two_factor_interactions" if maximum is None else "full_quadratic",
        numeric_factors=factors,
    )
    coding_scale = np.max(np.abs(rows.astype(float)), axis=0)
    matrix = selection.matrix
    if isinstance(matrix, Refusal):
        raise ValueError(f"Surface calibration design matrix was refused: {matrix.reason.value}")
    np.testing.assert_allclose(
        matrix,
        reference.prediction_rows(reference.coded * coding_scale),
        rtol=0,
        atol=1e-14,
    )
    corner = reference.coded[(reference.coded > 0).all(axis=1)][0]
    probes = np.stack((np.zeros(len(factors)), corner))
    shift = None if departure is None else departure[0] * reference.coded[:, 0] ** departure[1]
    return Surface(
        reference,
        selection,
        coding_scale,
        _truth(reference.coded, maximum),
        probes,
        _truth(probes, maximum),
        maximum,
        shift,
    )


def _surfaces() -> dict[str, Surface]:
    return {
        "A": _surface(np.vstack((factorial(3), np.zeros((4, 3), dtype=int))), departure=(-0.8, 2)),
        "D": _surface(composite(3, Decimal("1.681792830507429"), 6), (0.58, -0.58, 0.58), (1.1, 3)),
        "E": _surface(composite(2, Decimal("1.414213562373095"), 5), (0.75, -0.55)),
    }


def _fit(surface: Surface, responses: np.ndarray) -> StudyEffects:
    result = fit_effects_design(
        surface.selection,
        [[response] for response in responses.tolist()],
        Scale.RAW,
        test_level=CALIBRATION_TEST_LEVEL,
        power=DETECTABLE_POWER,
        max_cells=None,
        declared_numeric=surface.reference.factors,
    )
    assert isinstance(result, StudyEffects), result
    assert result.fit_checks.lack_of_fit.p_value is not None, result.fit_checks.lack_of_fit
    return result


def _covers(bounds: Sequence[float], value: float) -> bool:
    return bool(bounds[0] <= value <= bounds[1])


def _campaign(name: str, surface: Surface, index: int, seeds: tuple[int, int]) -> Record:
    rng = np.random.Generator(np.random.PCG64(seeds[0]))
    responses = surface.run_means + rng.normal(0, NOISE_SD, len(surface.run_means))
    new_runs = surface.probe_means + rng.normal(0, NOISE_SD, len(surface.probes))
    fitted = _fit(surface, responses)
    curvature = fitted.fit_checks.curvature
    canonical = fitted.canonical_analysis
    stationary = canonical.surfaces[0].stationary_point if canonical else None
    probes = surface.probes * surface.coding_scale
    points = (
        probes if stationary is None else [*probes, [coordinate.coded for coordinate in stationary]]
    )

    assert isinstance(surface.selection.matrix, np.ndarray)
    ols = EffectsOLS(
        surface.selection.matrix, responses, log_scale=False, test_level=CALIBRATION_TEST_LEVEL
    )
    estimate = np.vectorize(ols.estimate, signature="(p)->(),()", otypes=(float, float))
    predictions = intervals(
        surface.reference,
        surface.reference.prediction_rows(points),
        lambda rows: estimate(rows)[0],
        lambda rows: estimate(rows)[1],
        ols.sd,
        ols.df,
    )
    outcomes: dict[str, bool | None] = {
        "false_lack_of_fit": "lack_of_fit_resolved" in fitted.warnings,
        "false_curvature": (
            "curvature_resolved" in fitted.warnings if curvature.p_value is not None else None
        ),
        "lack_of_fit_power": None,
        "stationary_mean": None,
    }
    for probe, prediction, mean, new_run in zip(
        ("center", "factorial"), predictions[:2], surface.probe_means, new_runs, strict=True
    ):
        outcomes[f"{probe}_mean"] = _covers(prediction["confidence"], mean)
        outcomes[f"{probe}_prediction"] = _covers(prediction["prediction"], new_run)
    if surface.maximum is not None:
        outcomes["stationary_mean"] = stationary is not None and _covers(
            predictions[-1]["confidence"], PEAK_RESPONSE
        )
    if surface.departure is not None:
        alternative_rng = np.random.Generator(np.random.PCG64(seeds[1]))
        shifted = surface.run_means + surface.departure
        alternative = _fit(surface, shifted + alternative_rng.normal(0, NOISE_SD, len(shifted)))
        outcomes["lack_of_fit_power"] = "lack_of_fit_resolved" in alternative.warnings
    return {
        "kind": "campaign",
        "variant": name,
        "index": index,
        "seeds": list(seeds[:1] if surface.departure is None else seeds),
        "outcomes": outcomes,
        "curvature_reason": curvature.reason,
        "stationary_classification": canonical.classification if canonical else None,
    }


def tally(records: Sequence[Record]) -> dict[str, Record]:
    """Count outcomes and give a Wilson interval over campaigns with a measurement."""
    results = {}
    for name in records[0]["outcomes"]:
        measured = [value for record in records if (value := record["outcomes"][name]) is not None]
        count, tested = sum(measured), len(measured)
        interval = binomtest(count, tested).proportion_ci(method="wilson") if tested else None
        results[name] = {
            "count": count,
            "campaigns": len(records),
            "tested": tested,
            "rate": count / tested if tested else None,
            "wilson_95": [interval.low, interval.high] if interval is not None else None,
        }
    return results


def main(argv: Sequence[str] | None = None) -> int:
    """Run the missing campaigns and tally the requested indices from the checkpoint."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaigns", type=int, required=True, help="campaign indices per design")
    parser.add_argument("--base-seed", type=int, default=DEFAULT_BASE_SEED)
    parser.add_argument("--out", type=Path, required=True, help="result JSON path")
    args = parser.parse_args(argv)
    try:
        seed_base(args.base_seed, args.campaigns - 1, Stream.TRUTH)
    except ValueError as error:
        parser.error(str(error))

    surfaces = _surfaces()
    streams = dict(zip(surfaces, Stream, strict=True))
    design = {
        name: {
            "model": surface.selection.model,
            "planned": surface.selection.planned,
            "run_means": surface.run_means.tolist(),
            "probes": surface.probes.tolist(),
            "probe_means": surface.probe_means.tolist(),
            "maximum": surface.maximum,
            "departure": None if surface.departure is None else surface.departure.tolist(),
        }
        for name, surface in surfaces.items()
    }
    instrument = {
        "version": 1,
        "base_seed": args.base_seed,
        "seed_rule": f"base_seed + (index * {len(Stream)} + stream) * {SLOTS} + slot",
        "streams": streams,
        "slots": {"nominal_and_prediction": 1, "departure": 2},
        "study_model_version": STUDY_MODEL_VERSION,
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "noise_sd": NOISE_SD,
        "test_level": CALIBRATION_TEST_LEVEL,
        "peak_response": PEAK_RESPONSE,
        "design": canonical_digest(design, ASCII_COMPACT_FINITE),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = Checkpoint(args.out.with_suffix(".jsonl"), {"kind": "header", **instrument})
    results = {}
    for name, surface in surfaces.items():
        records = []
        for index in range(args.campaigns):
            key = ("campaign", name, index)
            if key not in checkpoint.records:
                first = seed_base(args.base_seed, index, streams[name])
                checkpoint.add(_campaign(name, surface, index, (first + 1, first + 2)))
            records.append(checkpoint.records[key])
        results[name] = {
            "rates": tally(records),
            "curvature_refusals": Counter(
                record["curvature_reason"] for record in records if record["curvature_reason"]
            ),
            "stationary_classifications": Counter(
                kind for record in records if (kind := record["stationary_classification"])
            ),
        }
        print(f"{name}: tallied {len(records)} campaigns", flush=True)
    report = {
        "instrument": {
            **instrument,
            "commit": _git("rev-parse", "HEAD"),
            "dirty": bool(_git("status", "--porcelain")),
            "campaigns_per_design": args.campaigns,
            "checkpoint_lines_skipped": checkpoint.skipped,
        },
        "design": design,
        "results": results,
    }
    args.out.write_bytes(canonical_bytes(report, ASCII_SPACED) + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
