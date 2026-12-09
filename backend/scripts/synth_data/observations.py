"""Calculate synthetic reported metrics from their exported observed inputs."""

from __future__ import annotations

from bisect import bisect_left

from scripts.synth_data.models import SamplePoint

PRODUCT = "Product Concentration (g/L)"
VOLUME = "Vessel Volume (L)"
VCD = "Viable Cell Density (10^6 cells/mL)"
IVCD = "IVCD (10^6 cell day/mL)"
DERIVED = {"Product (kg)", IVCD}


def observation_aliases(model_key: str) -> dict[str, str]:
    """Return aliases for the family's sampled analytes."""
    if model_key == "yeast_ethanol":
        return {PRODUCT: "Ethanol (g/L)"}
    if model_key == "penicillium_penicillin":
        return {PRODUCT: "Penicillin (g/L)"}
    return {}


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


def derive_observations(series: dict[str, list[SamplePoint]], aliases: dict[str, str]) -> None:
    """Refresh canonical aliases and derive metrics from serialized-input precision."""
    for points in series.values():
        for point in points:
            if point.value is not None:
                point.value = round(point.value, 5)
    for alias, measured in aliases.items():
        series[alias] = [point.model_copy() for point in series[measured]]
    if IVCD in series:
        total = 0.0
        points = series[VCD]
        integral = []
        complete = bool(points and points[0].time_h == 0)
        for index, point in enumerate(points):
            value = point.value
            complete = complete and value is not None
            if complete and index and value is not None:
                previous = points[index - 1]
                if previous.value is None:
                    raise ValueError(f"Missing {VCD} reading at {previous.time_h} h")
                total += (previous.value + value) * (point.time_h - previous.time_h) / 48.0
            integrated = round(total, 5) if complete else None
            integral.append(SamplePoint(time_h=point.time_h, value=integrated))
        series[IVCD] = integral
    if "Product (kg)" in series:
        derived = []
        for point in series["Product (kg)"]:
            t = point.time_h
            value = None
            if point.value is not None:
                p = value_at(series, PRODUCT, t)
                v = value_at(series, VOLUME, t)
                if p is not None and v is not None:
                    value = p * v / 1000.0
            derived.append(SamplePoint(time_h=t, value=None if value is None else round(value, 5)))
        series["Product (kg)"] = derived
