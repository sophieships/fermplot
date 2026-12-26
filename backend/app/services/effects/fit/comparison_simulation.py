"""Scrambled Sobol estimates for common-control contrast families."""

from collections.abc import Iterator, Sequence

import numpy as np
from scipy.spatial.distance import cdist
from scipy.special import ndtri
from scipy.stats import chi2, qmc

_SIMULATION_DRAWS = 2**18
_DRAW_CHUNK = 2**14
_DRAW_ELEMENTS = 2**21


def contrast_spectrum(shape: np.ndarray) -> tuple[np.ndarray, float]:
    """Return retained principal loadings and the smallest-to-largest eigenvalue ratio."""
    eigenvalues, vectors = np.linalg.eigh(shape)
    kept = eigenvalues > 1e-12 * eigenvalues[-1]
    return vectors[:, kept] * np.sqrt(eigenvalues[kept]), float(eigenvalues[0] / eigenvalues[-1])


def _draw_chunk(size: int) -> int:
    return min(_DRAW_CHUNK, 1 << ((_DRAW_ELEMENTS // size).bit_length() - 1))


def _simulation_chunks(
    loadings: np.ndarray, df: int, chunk: int
) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    sobol = qmc.Sobol(d=loadings.shape[1] + 1, scramble=True, seed=0)
    for _ in range(_SIMULATION_DRAWS // chunk):
        draws = sobol.random(chunk)
        statistics = ndtri(draws[:, :-1]) @ loadings.T
        scale = np.sqrt(chi2.ppf(draws[:, -1], df) / df)
        yield statistics, scale


def simulated_critical(loadings: np.ndarray, df: int, target: float, one_sided: bool) -> float:
    """Estimate the maximum-t quantile on the retained directions."""
    maxima = np.empty(_SIMULATION_DRAWS)
    chunk = _draw_chunk(len(loadings))
    for index, (statistics, scale) in enumerate(_simulation_chunks(loadings, df, chunk)):
        if not one_sided:
            np.abs(statistics, out=statistics)
        maxima[index * chunk : (index + 1) * chunk] = statistics.max(axis=1) / scale
    return float(np.quantile(maxima, target))


def simulated_best_criticals(
    rows: np.ndarray, controls: Sequence[int], df: int, target: float
) -> np.ndarray:
    """Share simulated level means across the selected control families."""
    sd = np.linalg.norm(rows, axis=1)
    standardized = rows / sd[:, None]
    loadings, _ = contrast_spectrum(standardized @ standardized.T)
    loadings *= sd[:, None]
    errors = cdist(rows, rows)
    opponents = [np.flatnonzero(errors[i] > 0) for i in controls]
    inverse_errors = [1 / errors[i, rivals] for i, rivals in zip(controls, opponents, strict=True)]

    position = (_SIMULATION_DRAWS - 1) * target
    fraction = position % 1
    chunk = _draw_chunk(len(rows))
    tail = np.full((len(controls), chunk + _SIMULATION_DRAWS - int(position)), -np.inf)
    for means, scale in _simulation_chunks(loadings, df, chunk):
        means /= scale[:, None]
        for output, i, rivals, inverse in zip(
            tail, controls, opponents, inverse_errors, strict=True
        ):
            output[:chunk] = ((means[:, rivals] - means[:, [i]]) * inverse).max(axis=1)
        tail.partition(chunk, axis=1)
    if not fraction:
        return tail[:, chunk]
    tail.partition((chunk, chunk + 1), axis=1)
    lower, upper = tail[:, chunk : chunk + 2].T
    return lower + fraction * (upper - lower)
