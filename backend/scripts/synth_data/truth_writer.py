"""Truth JSON writer for synthetic data artifacts."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from scripts.synth_data.models import SamplePoint
from scripts.synth_data.organisms.balance import POOL_COLUMNS, SAMPLED_VOLUME


def specific_rate_truth(
    rows: list[dict[str, float]], series: dict[str, list[SamplePoint]]
) -> dict[str, dict[str, list[float]]]:
    """Pair clean formation and exposure at assays and common-window endpoints."""
    (biomass_column, *_), _ = POOL_COLUMNS["biomass"]
    if biomass_column not in series:
        return {}

    def dense(column: str) -> np.ndarray:
        return np.fromiter((row[column] for row in rows), dtype=float, count=len(rows))

    clock = dense("Time (h)")
    volume = dense("Vessel Volume (L)")
    withdrawn_l = np.diff(dense(SAMPLED_VOLUME), prepend=0.0)
    biomass = dense(biomass_column)
    biomass_g = biomass * volume
    # End each integration step before the instantaneous sample withdrawal.
    right_g = biomass_g[1:] + biomass[1:] * withdrawn_l[1:]
    exposure = np.r_[0.0, np.cumsum(np.diff(clock) * (biomass_g[:-1] + right_g) / 2)]
    biomass_times = {point.time_h for point in series[biomass_column] if point.value is not None}
    truth = {}
    for pool in ("biomass", "glucose", "ethanol"):
        (column, *_), delivered = POOL_COLUMNS[pool]
        if column not in series:
            continue
        assay_times = {point.time_h for point in series[column] if point.value is not None}
        times = sorted(assay_times | biomass_times)
        concentration = biomass if pool == "biomass" else dense(column)
        formation = concentration * volume + np.cumsum(concentration * withdrawn_l)
        if delivered is not None and delivered in rows[0]:
            formation -= 1000 * dense(delivered)
        truth[pool] = {
            "times_h": times,
            "net_formation_g": np.interp(times, clock, formation - formation[0]).tolist(),
            "biomass_exposure_g_h": np.interp(times, clock, exposure).tolist(),
        }
    return truth


def write_truth(path: Path, payload: dict[str, object]) -> None:
    """Write deterministic truth metadata."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
