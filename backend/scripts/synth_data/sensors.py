"""Sample schedules and deterministic sensor and assay realism.

Online sensors get white noise, a slow drift and quantisation appropriate to the probe.
Offline assays are taken on an irregular day-shift schedule with per-metric CV, LOQ floors
and reporting resolution; not every metric is measured at every sample event, and about
one run in ten misses one sample.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass

import numpy as np

from scripts.synth_data.models import SamplePoint
from scripts.synth_data.organisms.chemistry import INLET_FLOW_COLUMN, INLET_OXYGEN_COLUMN

ONLINE_INTERVAL_H = 0.25


@dataclass(frozen=True)
class OnlineSpec:
    """Noise model for an online sensor column."""

    accuracy_fraction: float = 0.0
    accuracy_abs: float = 0.0
    white_fraction: float = 0.0
    white_abs: float = 0.0
    drift_fraction: float = 0.0
    drift_abs: float = 0.0
    quantum: float = 0.0
    quantum_relative_to_scale: bool = False


@dataclass(frozen=True)
class OfflineSpec:
    """Assay error model for an offline or calculated column."""

    cv: float
    loq: float = 0.0
    decimals: int = 2
    every: int = 1
    ceiling: float | None = None
    max_sd: float | None = None  # absolute cap on the assay sd (diluted high-range samples)


ONLINE_SPECS: dict[str, OnlineSpec] = {
    "DO (%)": OnlineSpec(white_abs=0.35, drift_abs=1.2, quantum=0.1),
    "pH": OnlineSpec(white_abs=0.003, drift_abs=0.015, quantum=0.01),
    "Temperature (C)": OnlineSpec(white_abs=0.02, drift_abs=0.03, quantum=0.01),
    "Agitation (RPM)": OnlineSpec(quantum=1.0),
    "Base Weight (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "Vessel Weight (kg)": OnlineSpec(
        accuracy_fraction=0.001,
        white_fraction=0.0002,
        quantum=0.001,
        quantum_relative_to_scale=True,
    ),
    "Vessel Volume (L)": OnlineSpec(
        accuracy_fraction=0.001,
        white_fraction=0.0002,
        quantum=0.001,
        quantum_relative_to_scale=True,
    ),
    "Sampled Volume (L)": OnlineSpec(),
    "Feed Delivered (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "Amino Acids Delivered (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "Glucose Delivered (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "Glycerol Delivered (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "Methanol Delivered (kg)": OnlineSpec(quantum=0.0005, quantum_relative_to_scale=True),
    "OUR (mmol/L*hr)": OnlineSpec(white_fraction=0.02, drift_fraction=0.01, quantum=0.1),
    "CER (mmol/L*hr)": OnlineSpec(white_fraction=0.02, drift_fraction=0.01, quantum=0.1),
    "O2 (%)": OnlineSpec(accuracy_abs=0.02, white_abs=0.02, drift_abs=0.03, quantum=0.01),
    "CO2 (%)": OnlineSpec(accuracy_abs=0.01, white_abs=0.01, drift_fraction=0.01, quantum=0.01),
    INLET_FLOW_COLUMN: OnlineSpec(quantum=0.001),
    INLET_OXYGEN_COLUMN: OnlineSpec(quantum=0.01),
    "Foam Proxy": OnlineSpec(white_abs=0.01, quantum=0.001),
    "Broth Viscosity (cP)": OnlineSpec(white_fraction=0.02, quantum=0.01),
}
DEFAULT_ONLINE = OnlineSpec(white_fraction=0.005, quantum=0.001)

OFFLINE_SPECS: dict[str, OfflineSpec] = {
    "OD 600": OfflineSpec(cv=0.04, loq=0.05, decimals=2),
    "Dry Cell Weight (g/L)": OfflineSpec(cv=0.05, loq=0.1, decimals=2),
    "Viable Cell Density (10^6 cells/mL)": OfflineSpec(cv=0.05, loq=0.05, decimals=2),
    "Viability (%)": OfflineSpec(cv=0.01, decimals=1, ceiling=100.0),
    "Product Concentration (g/L)": OfflineSpec(cv=0.06, loq=0.02, decimals=3),
    "Product (kg)": OfflineSpec(cv=0.06, decimals=5),
    "Penicillin (g/L)": OfflineSpec(cv=0.06, loq=0.02, decimals=3),
    "Ethanol (g/L)": OfflineSpec(cv=0.04, loq=0.1, decimals=2),
    "Amino Acids (g/L)": OfflineSpec(cv=0.05, loq=0.05, decimals=3),
    "Glucose (g/L)": OfflineSpec(cv=0.04, loq=0.05, decimals=2, max_sd=3.0),
    "Glycerol (g/L)": OfflineSpec(cv=0.04, loq=0.05, decimals=2),
    "Methanol (g/L)": OfflineSpec(cv=0.05, loq=0.05, decimals=2),
    "Acetate (g/L)": OfflineSpec(cv=0.05, loq=0.05, decimals=2),
    "Lactate (g/L)": OfflineSpec(cv=0.04, loq=0.05, decimals=2),
    "Lactose (g/L)": OfflineSpec(cv=0.04, loq=0.1, decimals=2),
    "Ammonia (mM)": OfflineSpec(cv=0.05, loq=0.05, decimals=2),
    "Glutamine (mM)": OfflineSpec(cv=0.05, loq=0.05, decimals=2, every=2),
    "Glutamate (mM)": OfflineSpec(cv=0.05, loq=0.05, decimals=2, every=2),
    "Osmolality (mOsm/kg)": OfflineSpec(cv=0.01, decimals=0, every=2),
    "IVCD (10^6 cell day/mL)": OfflineSpec(cv=0.03, decimals=2),
    "Cell Diameter (um)": OfflineSpec(cv=0.015, decimals=1, every=2),
    "Protease Activity (AU/mL)": OfflineSpec(cv=0.08, loq=0.02, decimals=3),
    "Foam Proxy": OfflineSpec(cv=0.08, loq=0.01, decimals=3),
    "Total Nitrogen (g/L)": OfflineSpec(cv=0.05, loq=0.05, decimals=2, every=2),
}
DEFAULT_OFFLINE = OfflineSpec(cv=0.05, decimals=3)


def sample_schedule(
    seed: int,
    duration_h: float,
    profile: str,
    *,
    batch_end_h: float | None = None,
) -> list[float]:
    """Return deterministic offline sample times for a run.

    ``microbial``: hourly through the batch phase (capped at 8 h), then every 2 h on the day
    shift and every 4 h overnight. ``cell_culture``: daily at the morning sample with an
    occasional afternoon sample. ``long_batch``: every 8 h with a day-shift bias.
    ``methanol_induction``: every 2 h through the batch phase, then 4 h by day and 6 h
    overnight. About one run in ten loses one interior sample.
    """
    rng = np.random.default_rng((seed * 7919 + 17) % (2**32))
    times: list[float] = [0.0]
    if profile == "cell_culture":
        t = 24.0
        while t < duration_h - 1.0:
            times.append(t + float(rng.normal(0.0, 0.5)))
            if rng.random() < 0.2:
                times.append(t + 7.0 + float(rng.normal(0.0, 0.3)))
            t += 24.0
    elif profile == "long_batch":
        t = 8.0
        while t < duration_h - 2.0:
            jitter = 0.6 if (t % 24.0) < 12.0 else 1.5
            times.append(t + float(rng.normal(0.0, jitter)))
            t += 8.0
    elif profile == "methanol_induction":
        # Every 2 h through the batch phase so the exponential is visible, then every 4 h on
        # the day shift and 6 h overnight across a multi-day induction (Pichia programs).
        dense_until = min(12.0, math.ceil(batch_end_h or 12.0))
        t = 1.0
        while t < dense_until:
            times.append(t + float(rng.normal(0.0, 0.05)))
            t += 2.0
        t = dense_until
        while t < duration_h - 0.75:
            times.append(t + float(rng.normal(0.0, 0.1)))
            t += 4.0 if (t % 24.0) < 12.0 else 6.0
    else:
        dense_until = min(8.0, math.ceil(batch_end_h or 8.0))
        t = 1.0
        while t < dense_until:
            times.append(t + float(rng.normal(0.0, 0.05)))
            t += 1.0
        t = dense_until
        while t < duration_h - 0.75:
            hour_of_day = t % 24.0
            times.append(t + float(rng.normal(0.0, 0.08)))
            t += 2.0 if hour_of_day < 12.0 else 4.0
    times.append(duration_h)
    if rng.random() < 0.10 and len(times) > 10:
        times.pop(int(rng.integers(8, len(times) - 1)))
    cleaned: list[float] = []
    for value in times:
        value = round(max(0.0, min(duration_h, value)) / 0.05) * 0.05
        if not cleaned or value > cleaned[-1] + 0.3:
            cleaned.append(round(value, 3))
    if cleaned[-1] < duration_h - 1e-9:
        cleaned.append(round(duration_h, 3))
    return cleaned


def sample_online(
    rows: list[dict[str, float]],
    metric: str,
    *,
    seed: int,
    scale_l: float,
    interval_h: float = ONLINE_INTERVAL_H,
) -> list[SamplePoint]:
    """Sample a dense online column on a fixed grid with probe noise."""
    spec = ONLINE_SPECS.get(metric, DEFAULT_ONLINE)
    rng = np.random.default_rng((seed * 104729 + _metric_salt(metric)) % (2**32))
    accuracy = float(rng.uniform(-1.0, 1.0))
    drift = 0.0
    previous_time = 0.0
    quantum = spec.quantum
    if spec.quantum_relative_to_scale and scale_l > 20.0:
        quantum *= 10.0 ** math.floor(math.log10(scale_l / 2.0))
    sampled: list[SamplePoint] = []
    previous: float | None = None
    next_time = 0.0
    cumulative = _is_cumulative(metric)
    for row in rows:
        time_h = row["Time (h)"]
        if time_h + 1e-9 < next_time:
            continue
        value = row[metric]
        elapsed_h = max(time_h - previous_time, 0.0)
        drift = max(-1.0, min(1.0, drift + float(rng.normal(0.0, 0.08 * math.sqrt(elapsed_h)))))
        previous_time = time_h
        noisy = value + accuracy * (spec.accuracy_abs + spec.accuracy_fraction * abs(value))
        noisy += drift * (spec.drift_abs + spec.drift_fraction * abs(value))
        noisy += float(rng.normal(0.0, spec.white_abs + spec.white_fraction * abs(value)))
        if quantum > 0:
            noisy = round(noisy / quantum) * quantum
        if _cannot_be_negative(metric):
            noisy = max(0.0, noisy)
        if cumulative and previous is not None:
            noisy = max(previous, noisy)
        previous = noisy
        sampled.append(SamplePoint(time_h=round(time_h, 3), value=round(noisy, 6)))
        next_time += interval_h
    return sampled


def sample_offline(
    rows: list[dict[str, float]],
    metric: str,
    times_h: list[float],
    *,
    seed: int,
    from_h: float = 0.0,
    every: int | None = None,
) -> list[SamplePoint]:
    """Sample a dense column at scheduled sample times with assay error and LOQ."""
    spec = OFFLINE_SPECS.get(metric, DEFAULT_OFFLINE)
    rng = np.random.default_rng((seed * 15485863 + _metric_salt(metric)) % (2**32))
    stride = every or spec.every
    lookup = _row_lookup(rows)
    sampled: list[SamplePoint] = []
    for index, time_h in enumerate(times_h):
        clean = lookup(time_h)[metric]
        measured = time_h + 1e-9 >= from_h and (index % stride == 0 or index == len(times_h) - 1)
        if not measured:
            sampled.append(SamplePoint(time_h=round(time_h, 3), value=None))
            continue
        sd = spec.cv * abs(clean)
        if spec.max_sd is not None:
            sd = min(sd, spec.max_sd)
        noisy = clean + float(rng.normal(0.0, sd)) + float(rng.normal(0.0, 0.25 * spec.loq))
        if spec.ceiling is not None:
            noisy = min(noisy, spec.ceiling)
        if _cannot_be_negative(metric):
            noisy = max(0.0, noisy)
        if spec.loq > 0 and noisy < spec.loq:
            noisy = 0.0 if noisy < 0.5 * spec.loq else spec.loq
        sampled.append(SamplePoint(time_h=round(time_h, 3), value=round(noisy, spec.decimals)))
    return sampled


def sample_metric(
    rows: list[dict[str, float]],
    metric: str,
    interval_h: float,
    *,
    seed: int,
    noise_fraction: float,
) -> list[SamplePoint]:
    """Sample a dense metric at a fixed interval with proportional Gaussian noise.

    Kept for callers that want a plain fixed-grid sampler without probe models.
    """
    rng = np.random.default_rng(seed + sum(ord(char) for char in metric))
    next_time = 0.0
    sampled: list[SamplePoint] = []
    previous_value: float | None = None
    for row in rows:
        time_h = row["Time (h)"]
        if time_h + 1e-9 < next_time:
            continue
        value = row[metric]
        noise_scale = max(abs(value) * noise_fraction, noise_fraction)
        noisy = value + float(rng.normal(0.0, noise_scale))
        if _cannot_be_negative(metric):
            noisy = max(0.0, noisy)
        if _is_cumulative(metric) and previous_value is not None:
            noisy = max(previous_value, noisy)
        previous_value = noisy
        sampled.append(SamplePoint(time_h=round(time_h, 3), value=round(noisy, 5)))
        next_time += interval_h
    return sampled


def _row_lookup(rows: list[dict[str, float]]):
    times = [row["Time (h)"] for row in rows]

    def lookup(time_h: float) -> dict[str, float]:
        index = bisect_left(times, time_h - 1e-9)
        return rows[min(index, len(rows) - 1)]

    return lookup


def _metric_salt(metric: str) -> int:
    return sum((i + 1) * ord(char) for i, char in enumerate(metric))


def _cannot_be_negative(metric: str) -> bool:
    """Return True for metrics where sensor noise should not cross below zero."""
    # Substring match: add a token here for any new metric that must stay >= 0. Broad tokens
    # like "od" also catch "Product"/"Productivity", which are non-negative too.
    lower = metric.lower()
    tokens = [
        "od",
        "density",
        "weight",
        "delivered",
        "concentration",
        "product",
        "productivity",
        "yield",
        "amino acids",
        "glucose",
        "glycerol",
        "methanol",
        "ethanol",
        "acetate",
        "lactate",
        "lactose",
        "ammonia",
        "glutamine",
        "glutamate",
        "osmolality",
        "ivcd",
        "diameter",
        "protease",
        "foam",
        "viscosity",
        "penicillin",
        "cer",
        "our",
        "agitation",
        "do ",
        "do (",
        "viability",
        "o2 (",
        "co2 (",
        "nitrogen",
    ]
    return any(token in lower for token in tokens)


def _is_cumulative(metric: str) -> bool:
    """Return True for emitted metrics that should be monotonic after noise."""
    lower = metric.lower()
    return "delivered" in lower or "base weight" in lower or "sampled volume" in lower
