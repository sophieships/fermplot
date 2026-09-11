"""Validate corresponding sparse coordinates in query and saved evidence series."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.schemas.artifacts import SeriesEvidence
    from app.schemas.scientific_queries import QuerySeries


def validate_series_coordinates(series: SeriesEvidence | QuerySeries) -> None:
    """Refuse unequal coordinates, inconsistent point counts or unordered times."""
    lengths = {
        len(series.observation_origins),
        len(series.times),
        len(series.timestamps),
        len(series.values),
        len(series.qualities),
        len(series.gap_after),
        series.retained_point_count,
    }
    if len(lengths) != 1:
        raise ValueError("Every series coordinate must have the same length")
    if series.original_point_count != series.retained_point_count + series.excluded_point_count:
        raise ValueError("Retained and excluded points must account for the original count")
    if series.times != sorted(series.times):
        raise ValueError("points must be sorted by time_hours")
