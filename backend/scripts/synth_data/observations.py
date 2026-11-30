"""Calculate synthetic reported metrics from their exported observed inputs."""

from __future__ import annotations

from bisect import bisect_left

from scripts.synth_data.models import SamplePoint

PRODUCT = "Product Concentration (g/L)"
VOLUME = "Vessel Volume (L)"
DCW = "Dry Cell Weight (g/L)"
VCD = "Viable Cell Density (10^6 cells/mL)"
IVCD = "IVCD (10^6 cell day/mL)"
QP = "Cell Specific Productivity (pg/cell/day)"
DERIVED = {"Product (kg)", "Productivity (g/L/h)", "Yield (%)", IVCD, QP}


def observation_contract(model_key: str) -> dict:
    """Return assay aliases and the family's existing yield definition."""
    substrates = ["Glucose (g/L)"]
    feeds = ["Glucose Delivered (kg)"]
    alias = None
    basis = "net_biomass"
    theoretical = 1.0
    if model_key == "pichia_methanol":
        substrates = ["Glycerol (g/L)", "Methanol (g/L)"]
        feeds = ["Glycerol Delivered (kg)", "Methanol Delivered (kg)"]
    elif model_key == "yeast_ethanol":
        alias, basis = "Ethanol (g/L)", "retained_product"
        theoretical = 2 * 46.069 / 180.156
    elif model_key == "penicillium_penicillin":
        substrates = ["Glucose (g/L)", "Lactose (g/L)"]
        alias, basis = "Penicillin (g/L)", "retained_product"
    elif model_key == "cho_fed_batch":
        substrates.append("Amino Acids (g/L)")
        feeds.append("Amino Acids Delivered (kg)")
        basis = "retained_product"
    elif model_key not in {
        "ecoli_glucose",
        "ecoli_glucose_baseline",
        "ecoli_recombinant",
        "bacillus_secreted",
    }:
        raise ValueError(f"No observation contract for {model_key}")
    return {
        "aliases": {PRODUCT: alias} if alias else {},
        "yield_substrates": substrates,
        "yield_feeds": feeds,
        "yield_basis": basis,
        "yield_theoretical_g_per_g": theoretical,
    }


def value_at(series: dict[str, list[SamplePoint]], metric: str, time_h: float) -> float | None:
    """Interpolate within observed intervals without bridging missing samples."""
    points = series[metric]
    if not points or time_h < points[0].time_h or time_h > points[-1].time_h:
        return None
    index = bisect_left([p.time_h for p in points], time_h)
    right = points[index]
    if right.time_h == time_h:
        return right.value
    left = points[index - 1]
    if left.value is None or right.value is None:
        return None
    return left.value + (right.value - left.value) * (time_h - left.time_h) / (
        right.time_h - left.time_h
    )


def derive_observations(series: dict[str, list[SamplePoint]], contract: dict) -> None:
    """Refresh canonical aliases and derive metrics from serialized-input precision."""
    for points in series.values():
        for point in points:
            if point.value is not None:
                point.value = round(point.value, 5)
    for alias, measured in contract["aliases"].items():
        series[alias] = [point.model_copy() for point in series[measured]]
    if IVCD in series:
        total = 0.0
        points = series[VCD]
        integral = []
        complete = bool(points and points[0].time_h == 0)
        for index, point in enumerate(points):
            complete = complete and point.value is not None
            if complete and index:
                previous = points[index - 1]
                total += (previous.value + point.value) * (point.time_h - previous.time_h) / 48.0
            integrated = round(total, 5) if complete else None
            integral.append(SamplePoint(time_h=point.time_h, value=integrated))
        series[IVCD] = integral
    for metric in ("Product (kg)", "Productivity (g/L/h)", QP, "Yield (%)"):
        if metric not in series:
            continue
        derived = []
        for point in series[metric]:
            t = point.time_h
            value = None
            if point.value is not None:
                p = value_at(series, PRODUCT, t)
                v = value_at(series, VOLUME, t)
                if metric == "Product (kg)" and p is not None and v is not None:
                    value = p * v / 1000.0
                elif metric == "Productivity (g/L/h)" and p is not None:
                    value = p / t if t else 0.0
                elif metric == QP and p is not None:
                    ivcd = value_at(series, IVCD, t)
                    if ivcd is not None:
                        value = p * 1000 / ivcd if ivcd > 0.05 else 0.0
                elif metric == "Yield (%)":
                    value = _yield(series, contract, t)
            derived.append(SamplePoint(time_h=t, value=None if value is None else round(value, 5)))
        series[metric] = derived


def _yield(series: dict, contract: dict, t: float) -> float | None:
    substrates = contract["yield_substrates"]
    feeds = contract["yield_feeds"]
    if any(value_at(series, key, t) is None for key in [VOLUME, *substrates, *feeds]):
        return None
    if any(value_at(series, key, 0) is None for key in [VOLUME, *substrates]):
        return None
    v0, v = value_at(series, VOLUME, 0), value_at(series, VOLUME, t)
    consumed = (
        sum(value_at(series, key, 0) for key in substrates) * v0
        + sum(value_at(series, key, t) for key in feeds) * 1000
        - sum(value_at(series, key, t) for key in substrates) * v
    )
    if consumed <= 0:
        return None
    if contract["yield_basis"] == "net_biomass":
        x, x0 = value_at(series, DCW, t), value_at(series, DCW, 0)
        if x is None or x0 is None:
            return None
        numerator = max(x * v - x0 * v0, 0)
    else:
        p = value_at(series, PRODUCT, t)
        if p is None:
            return None
        numerator = p * v
    return 100 * numerator / consumed / contract["yield_theoretical_g_per_g"]
