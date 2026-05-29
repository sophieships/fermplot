"""CSV artifact writer matching FermPlot multi-frequency sample-data shape."""

from __future__ import annotations

import csv
from pathlib import Path

from scripts.synth_data.models import SamplePoint, SeriesGroup


def write_csv(
    path: Path,
    series: dict[str, list[SamplePoint]],
    groups: list[SeriesGroup],
) -> None:
    """Write sampled series as a rectangular multi-frequency CSV."""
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
                row.extend(_group_row(idx, series, group.metrics))
            writer.writerow(row)


def _build_header(groups: list[SeriesGroup]) -> list[str]:
    header: list[str] = []
    for group in groups:
        header.extend([group.time_column, *group.metrics])
    return header


def _group_row(
    idx: int,
    series: dict[str, list[SamplePoint]],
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
