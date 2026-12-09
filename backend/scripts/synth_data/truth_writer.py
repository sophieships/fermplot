"""Truth JSON writer for synthetic data artifacts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.db.seeds.cell_units import (
    CELL_DAYS,
    CELL_HOURS,
    CELLS_PER_LITER,
    GRAMS_PER_CELL_HOUR,
    MILLION_CELLS_PER_MILLILITER,
    PICOGRAMS_PER_CELL_DAY,
)
from app.services.unit_conversion import conversion_coefficients, normalize_value
from scripts.synth_data.models import SamplePoint
from scripts.synth_data.observations import PRODUCT, VCD, VOLUME
from scripts.synth_data.organisms.balance import POOL_COLUMNS, SAMPLED_VOLUME
from scripts.synth_data.organisms.parametric import CleanSimulation
from scripts.synth_data.productivity import PRODUCT_ASSAYS, opening_assay_time

_CELLS_PER_DENSITY_UNIT, _ = conversion_coefficients(MILLION_CELLS_PER_MILLILITER, CELLS_PER_LITER)
_DAYS_PER_HOUR, _ = conversion_coefficients(CELL_HOURS, CELL_DAYS)


def _dense(rows: list[dict[str, float]], column: str) -> np.ndarray:
    return np.fromiter((row[column] for row in rows), dtype=float, count=len(rows))


def _exposure(
    clock: np.ndarray, volume: np.ndarray, withdrawn_l: np.ndarray, biomass: np.ndarray
) -> np.ndarray:
    amount = biomass * volume
    # A draw reduces only the exposure after the instant it occurs.
    before_draw = amount[1:] + biomass[1:] * withdrawn_l[1:]
    return np.r_[0.0, np.cumsum(np.diff(clock) * (amount[:-1] + before_draw) / 2)]


def _formation(
    concentration: np.ndarray, volume: np.ndarray, withdrawn_l: np.ndarray
) -> np.ndarray:
    return concentration * volume + np.cumsum(concentration * withdrawn_l)


@dataclass(frozen=True, slots=True)
class ChoQpTruth:
    """Clean mean cell-specific productivity over a shared assay span."""

    start_hours: float
    end_hours: float
    net_formation_g: float
    ivcc_cell_days: float
    mean_qp_pg_per_cell_day: float


def cho_qp_truth(rows: list[dict[str, float]], start: float, end: float) -> ChoQpTruth:
    """Measure clean net product formation per integrated viable cell count."""
    clock = _dense(rows, "Time (h)")
    if not clock[0] <= start < end <= clock[-1]:
        raise ValueError(f"CHO qP window ({start}, {end}) is outside the clean trajectory")
    volume = _dense(rows, VOLUME)
    withdrawn_l = np.diff(_dense(rows, SAMPLED_VOLUME), prepend=0.0)
    density = _dense(rows, VCD) * float(_CELLS_PER_DENSITY_UNIT)
    exposure = _exposure(clock, volume, withdrawn_l, density)
    formation = _formation(_dense(rows, PRODUCT), volume, withdrawn_l)
    net_g = float(np.diff(np.interp([start, end], clock, formation))[0])
    cell_hours = float(np.diff(np.interp([start, end], clock, exposure))[0])
    qp = normalize_value(net_g / cell_hours, GRAMS_PER_CELL_HOUR, PICOGRAMS_PER_CELL_DAY)
    assert qp is not None
    return ChoQpTruth(start, end, net_g, cell_hours * float(_DAYS_PER_HOUR), qp)


def sampled_cho_qp_truth(
    rows: list[dict[str, float]], series: dict[str, list[SamplePoint]]
) -> ChoQpTruth | None:
    """Measure clean qP between the first and last shared exported assay times."""
    product, density = (
        [point.time_h for point in series[column] if point.value is not None]
        for column in (PRODUCT, VCD)
    )
    if not product or not density:
        return None
    start, end = max(product[0], density[0]), min(product[-1], density[-1])
    return cho_qp_truth(rows, start, end) if start < end else None


def sampled_product_yield_truth(
    rows: list[dict[str, float]], series: dict[str, list[SamplePoint]], model_key: str
) -> dict[str, float] | None:
    """Measure clean product yield over the shared span of the exported assays."""
    product, substrate = {
        "pichia_methanol": (PRODUCT, "methanol"),
        "yeast_ethanol": (POOL_COLUMNS["ethanol"][0][0], "glucose"),
        "penicillium_penicillin": ("Penicillin (g/L)", "glucose"),
    }.get(model_key, (PRODUCT, "glucose"))
    (substrate_column, *_), delivered = POOL_COLUMNS[substrate]
    if product not in series or substrate_column not in series:
        return None
    shared = {point.time_h for point in series[product] if point.value is not None} & {
        point.time_h for point in series[substrate_column] if point.value is not None
    }
    if len(shared) < 2:
        return None
    start, end = min(shared), max(shared)
    clock = _dense(rows, "Time (h)")
    volume = _dense(rows, VOLUME)
    withdrawals = np.diff(_dense(rows, SAMPLED_VOLUME), prepend=0.0)
    formed = _formation(_dense(rows, product), volume, withdrawals)
    remaining = _formation(_dense(rows, substrate_column), volume, withdrawals)
    if delivered is not None and delivered in rows[0]:
        remaining -= 1000 * _dense(rows, delivered)
    formed_g = float(np.diff(np.interp([start, end], clock, formed))[0])
    consumed_g = -float(np.diff(np.interp([start, end], clock, remaining))[0])
    if consumed_g <= 0:
        return None
    return {"start_hours": start, "end_hours": end, "value_g_per_g": formed_g / consumed_g}


def volumetric_productivity_truth(
    clean: CleanSimulation, series: dict[str, list[SamplePoint]], model_key: str
) -> dict[str, object]:
    """Compute whole-run productivity on the clean reactor clock and product ledger."""
    assay = PRODUCT_ASSAYS[model_key]
    ledger = clean.balance["species_ledger"][assay.pool]
    rows = clean.rows
    clock = _dense(rows, "Time (h)")
    start, end = float(clock[0]), float(clock[-1])
    measured_at = opening_assay_time(
        (point.time_h for point in series[assay.column] if point.value is not None), start, end
    )
    opening = start if measured_at is None else measured_at
    volume = _dense(rows, VOLUME)
    product = _dense(rows, assay.column)
    draws = np.diff(_dense(rows, SAMPLED_VOLUME), prepend=0.0)
    opening_g = (
        ledger["initial_g"]
        if measured_at is None
        else float(np.interp(opening, clock, product * volume))
    )
    _, delivery_column = POOL_COLUMNS[assay.pool]
    delivered_g = ledger["delivered_g"]
    if opening > start and delivered_g:
        if delivery_column is None:
            raise ValueError(f"No cumulative delivery column for {assay.pool} at {opening} h")
        delivered_g -= 1000 * float(np.interp(opening, clock, _dense(rows, delivery_column)))
    # The scheduled harvest sample is analytical. The final drain follows the last reading.
    sampled_g = ledger["withdrawn_g"] - float(np.interp(opening, clock, np.cumsum(product * draws)))
    partial_harvest_g = 0.0
    final_g = float(product[-1] * volume[-1])
    final_volume_l = float(volume[-1])
    volume_time_l_h = float(_exposure(clock, volume, draws, np.ones_like(volume))[-1])
    elapsed_h = end - start
    delivered_product_g = final_g + partial_harvest_g - opening_g - delivered_g
    return {
        "assay_column": assay.column,
        "pool": assay.pool,
        "start_hours": start,
        "end_hours": end,
        "opening_hours": opening,
        "opening_source": "measured" if measured_at is not None else "declared_zero",
        "opening_g": opening_g,
        "final_pre_harvest_g": final_g,
        "partial_harvest_g": partial_harvest_g,
        "analytical_sample_g": sampled_g,
        "product_fed_g": delivered_g,
        "final_pre_harvest_volume_l": final_volume_l,
        "elapsed_hours": elapsed_h,
        "volume_time_l_h": volume_time_l_h,
        "final_pre_harvest": delivered_product_g / (final_volume_l * elapsed_h),
        "culture_average": (delivered_product_g + sampled_g) / volume_time_l_h,
    }


def specific_rate_truth(
    rows: list[dict[str, float]], series: dict[str, list[SamplePoint]]
) -> dict[str, dict[str, list[float]]]:
    """Pair clean formation and exposure at assays and common-window endpoints."""
    (biomass_column, *_), _ = POOL_COLUMNS["biomass"]
    if biomass_column not in series:
        return {}

    clock = _dense(rows, "Time (h)")
    volume = _dense(rows, VOLUME)
    withdrawn_l = np.diff(_dense(rows, SAMPLED_VOLUME), prepend=0.0)
    biomass = _dense(rows, biomass_column)
    exposure = _exposure(clock, volume, withdrawn_l, biomass)
    biomass_times = {point.time_h for point in series[biomass_column] if point.value is not None}
    truth = {}
    for pool in ("biomass", "glucose", "ethanol"):
        (column, *_), delivered = POOL_COLUMNS[pool]
        if column not in series:
            continue
        assay_times = {point.time_h for point in series[column] if point.value is not None}
        times = sorted(assay_times | biomass_times)
        concentration = biomass if pool == "biomass" else _dense(rows, column)
        formation = _formation(concentration, volume, withdrawn_l)
        if delivered is not None and delivered in rows[0]:
            formation -= 1000 * _dense(rows, delivered)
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
