"""Full-resolution decisions and a bounded display of selected historical traces."""

from math import isfinite
from statistics import median
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from app.schemas.reference_sets import ReferenceBand, ReferenceDifference
from app.schemas.run_comparison_treatments import TreatmentPanel
from app.services.bracketed_linear import BracketedArray
from app.services.channel_decimation import GAP_FACTOR, retained_ranks
from app.services.treatment_statistics import treatment_grid, treatment_values

DISPLAY_POINTS = 1000
LIST_LIMIT = 25


def _ranked(
    target: BracketedArray, members: dict[UUID, BracketedArray], *, assay: bool, hold: bool
) -> tuple[int, list[ReferenceDifference], int, list[ReferenceDifference]]:
    """Count every qualifying observation before retaining the largest distances per panel."""
    outside: list[ReferenceDifference] = []
    between: list[ReferenceDifference] = []
    totals = [0, 0]
    for start in range(0, len(target.times), 32768):
        hours = target.times[start : start + 32768]
        y = target.values[start : start + 32768]
        # Cancellation near the end of a falling segment can dwarf the final value's spacing.
        scale = np.abs(y)
        sampled = np.stack(
            [trace.at(hours, hold=hold, bracket_scale=scale) for trace in members.values()]
        )
        n = np.isfinite(sampled).sum(axis=0)
        low = np.fmin.reduce(sampled, axis=0)
        high = np.fmax.reduce(sampled, axis=0)
        edge = np.clip(y, low, high)
        delta = y - edge
        tolerance = 4 * np.spacing(np.maximum(scale, np.abs(edge)))
        candidate = (n >= 3) & (np.abs(delta) > tolerance)
        estimated = np.zeros_like(candidate)
        if assay and candidate.any():
            # An observed tie establishes the same edge without interpolation.
            for limit in (low, high):
                measured = np.zeros_like(candidate)
                for row, trace in zip(sampled, members.values(), strict=True):
                    measured |= (row == limit) & np.isin(hours, trace.times)
                estimated |= ~measured
        for group, rows in enumerate((outside, between)):
            indices = np.flatnonzero(candidate & (estimated == bool(group)))
            totals[group] += len(indices)
            for i in indices[np.argsort(-np.abs(delta[indices]), kind="stable")[:LIST_LIMIT]]:
                brackets = {}
                if group:
                    for row, (key, trace) in zip(sampled, members.items(), strict=True):
                        if row[i] in (low[i], high[i]):
                            right = trace.times.searchsorted(hours[i])
                            if trace.times[right] != hours[i]:
                                brackets[str(key)] = (
                                    float(trace.times[right - 1]),
                                    float(trace.times[right]),
                                )
                rows.append(
                    ReferenceDifference(
                        hours=float(hours[i]),
                        value=float(y[i]),
                        n=int(n[i]),
                        difference=float(delta[i]),
                        brackets=brackets,
                    )
                )
            rows.sort(key=lambda row: -abs(row.difference))
            del rows[LIST_LIMIT:]
    return totals[0], outside, totals[1], between


def _continuous(
    trace: BracketedArray, grid: NDArray[np.float64], values: NDArray[np.float64]
) -> NDArray[np.bool_]:
    """Which adjacent grid times share an uninterrupted bracket, even after thinning?"""
    breaks = ~np.isfinite(trace.values[1:]) | ~np.isfinite(trace.values[:-1])
    if trace.capped and trace.median is not None:
        breaks |= np.diff(trace.times) > GAP_FACTOR * trace.median
    sections = np.searchsorted(trace.times[1:][breaks], grid, side="right")
    return np.isfinite(values[1:]) & np.isfinite(values[:-1]) & (np.diff(sections) == 0)


def reference_band(
    panel: TreatmentPanel,
    target_id: UUID,
    target: BracketedArray,
    members: dict[UUID, BracketedArray],
    excluded: dict[str, str],
    *,
    hold: bool,
) -> ReferenceBand:
    """Retain off-grid excursions without admitting interpolated targets as observations."""
    assay = panel.source_kind == "assay"
    count, outside, between_count, between = _ranked(target, members, assay=assay, hold=hold)
    traces = {target_id: target, **members}
    # Preserve sparse sample times, using Compare's regular grid once the union is too large.
    required = {row.hours for row in outside + between}
    for trace in traces.values():
        required.update([float(trace.times[0]), float(trace.times[-1])])
    times = treatment_grid(list(traces.values()), DISPLAY_POINTS - len(required), assay=True)
    grid = np.array(sorted(required.union(times)))
    band = ReferenceBand(
        panel=panel,
        hours=grid.tolist(),
        target=[],
        n=[],
        low=[],
        median=[],
        high=[],
        individual={},
        observed={},
        gaps={},
        stepped=hold,
        excluded=excluded,
        outside_count=count,
        differences=outside,
        between_count=between_count,
        between=between,
    )
    sampled = {}
    spanning = np.zeros(len(grid) - 1, dtype=int)
    for key, trace in traces.items():
        values = trace.at(grid, hold=hold)
        continuous = _continuous(trace, grid, values)
        band.gaps[str(key)] = np.flatnonzero(
            ~continuous & np.isfinite(values[:-1]) & np.isfinite(values[1:])
        ).tolist()
        if key == target_id:
            band.target = [float(y) if isfinite(y) else None for y in values]
        else:
            sampled[str(key)] = values
            spanning += continuous
        if assay:
            valid = np.flatnonzero(np.isfinite(trace.values))
            kept = valid[retained_ranks(trace.values[valid], DISPLAY_POINTS)]
            band.observed[str(key)] = [
                (float(trace.times[i]), float(trace.values[i])) for i in kept
            ]
    band.gaps["band"] = np.flatnonzero(spanning < 3).tolist()
    for column in zip(*sampled.values(), strict=True):
        points = [float(v) for v in column if isfinite(v)]
        stats = treatment_values(points)
        band.n.append(stats["n"])
        supported = len(points) >= 3
        band.low.append(stats["min"] if supported else None)
        band.high.append(stats["max"] if supported else None)
        band.median.append(median(points) if supported else None)
    for key, series in sampled.items():
        sparse = [
            float(v) if n < 3 and isfinite(v) else None for v, n in zip(series, band.n, strict=True)
        ]
        if any(v is not None for v in sparse):
            band.individual[key] = sparse
    return band
