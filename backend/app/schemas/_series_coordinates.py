"""Validate corresponding sparse coordinates in query and saved evidence series."""

from __future__ import annotations

from collections.abc import Sized
from typing import Protocol


class _SeriesCoordinates(Protocol):
    """Coordinates and point counts read by the shared series validator."""

    @property
    def observation_origins(self) -> Sized: ...

    @property
    def times(self) -> list[float]: ...

    @property
    def timestamps(self) -> Sized: ...

    @property
    def values(self) -> Sized: ...

    @property
    def qualities(self) -> Sized: ...

    @property
    def gap_after(self) -> Sized: ...

    @property
    def original_point_count(self) -> int: ...

    @property
    def retained_point_count(self) -> int: ...

    @property
    def excluded_point_count(self) -> int: ...


def validate_series_coordinates(series: _SeriesCoordinates) -> None:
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
