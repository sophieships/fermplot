"""CSV artifact writer matching FermPlot multi-frequency sample-data shape."""

from __future__ import annotations

import csv
from pathlib import Path

from scripts.synth_data.models import SamplePoint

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


def write_csv(path: Path, series: dict[str, list[SamplePoint]]) -> None:
    """Write sampled series as a rectangular multi-frequency CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    offline_len = len(series["OD 600"])
    process_len = len(series["DO (%)"])
    assay_len = len(series["Glucose (g/L)"])
    row_count = max(offline_len, process_len, assay_len)

    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for idx in range(row_count):
            row: list[float | str] = []
            row.extend(_group_row(idx, series, "Time (h)", ["OD 600", "Product (kg)"]))
            row.extend(
                _group_row(
                    idx,
                    series,
                    "Time (h).1",
                    [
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
                )
            )
            row.extend(
                _group_row(
                    idx,
                    series,
                    "Time (h).2",
                    [
                        "Glucose (g/L)",
                        "Dry Cell Weight (g/L)",
                        "Product Concentration (g/L)",
                        "Productivity (g/L/h)",
                        "Yield (%)",
                    ],
                )
            )
            writer.writerow(row)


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
