"""CSV artifact writer matching FermPlot multi-frequency sample-data shape."""

from __future__ import annotations

import csv
from pathlib import Path

from scripts.synth_data.models import SamplePoint, SeriesGroup

OFFLINE_COLUMNS = ["Time (h)", "OD 600", "Product (kg)"]
PROCESS_COLUMNS = [
    "Time (h).1",
    "DO (%)",
    "Glucose Delivered (kg)",
    "Feed Delivered (kg)",
    "CER (mmol/L*hr)",
    "Vessel Weight (kg)",
    "pH",
    "Temperature (C)",
    "Agitation (RPM)",
    "Base Weight (kg)",
    "Vessel Volume (L)",
]
ASSAY_COLUMNS = [
    "Time (h).2",
    "Glucose (g/L)",
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Productivity (g/L/h)",
    "Yield (%)",
]
HEADER = OFFLINE_COLUMNS + PROCESS_COLUMNS + ASSAY_COLUMNS
DEFAULT_GROUPS = [
    SeriesGroup(
        name="offline",
        time_column="Time (h)",
        metrics=["OD 600", "Product (kg)"],
        interval_h=4.0,
        noise_fraction=0.01,
    ),
    SeriesGroup(
        name="process",
        time_column="Time (h).1",
        metrics=[
            "DO (%)",
            "Glucose Delivered (kg)",
            "Feed Delivered (kg)",
            "CER (mmol/L*hr)",
            "Vessel Weight (kg)",
            "pH",
            "Temperature (C)",
            "Agitation (RPM)",
            "Base Weight (kg)",
            "Vessel Volume (L)",
        ],
        interval_h=0.25,
        noise_fraction=0.002,
    ),
    SeriesGroup(
        name="assay",
        time_column="Time (h).2",
        metrics=[
            "Glucose (g/L)",
            "Dry Cell Weight (g/L)",
            "Product Concentration (g/L)",
            "Productivity (g/L/h)",
            "Yield (%)",
        ],
        interval_h=4.0,
        noise_fraction=0.015,
    ),
]


def write_csv(
    path: Path,
    series: dict[str, list[SamplePoint]],
    groups: list[SeriesGroup] | None = None,
) -> None:
    """Write sampled series as a rectangular multi-frequency CSV."""
    groups = groups or DEFAULT_GROUPS
    header = _build_header(groups)
    path.parent.mkdir(parents=True, exist_ok=True)
    row_count = max(
        (len(series[group.metrics[0]]) for group in groups if group.metrics),
        default=0,
    )

    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for idx in range(row_count):
            row: list[float | str] = []
            for group in groups:
                row.extend(_group_row(idx, series, group.time_column, group.metrics))
            writer.writerow(row)


def _build_header(groups: list[SeriesGroup]) -> list[str]:
    header: list[str] = []
    for idx, group in enumerate(groups):
        time_column = "Time (h)" if idx == 0 else f"Time (h).{idx}"
        header.extend([time_column, *group.metrics])
    return header


def _group_row(
    idx: int,
    series: dict[str, list[SamplePoint]],
    time_column: str,
    metric_columns: list[str],
) -> list[float | str]:
    reference = series[metric_columns[0]]
    if idx >= len(reference):
        return ["", *([""] * len(metric_columns))]
    time_h = reference[idx].time_h
    values: list[float | str] = [time_h]
    for metric in metric_columns:
        if idx < len(series[metric]):
            value = series[metric][idx].value
            values.append("" if value is None else round(value, 5))
        else:
            values.append("")
    return values
