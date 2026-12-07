"""Dunnett and Hsu critical values for common-control contrast families."""

import math
from collections.abc import Iterable, Iterator, Sequence
from functools import lru_cache

import numpy as np
from scipy.optimize import brentq
from scipy.spatial.distance import cdist
from scipy.special import ndtr, ndtri, roots_legendre
from scipy.stats import chi, chi2, multivariate_t, norm, qmc, t

from app.core.digests import sha256_hex

_FALLBACK_BUDGET = 3600
_INTEGRATION_LIMIT = 7
_SIMULATION_DRAWS = 2**18
_DRAW_CHUNK = 2**14
_PRODUCT_TOLERANCE = 1e-10
_UNIT_TOLERANCE = 1e-12

type CriticalFamily = tuple[int | tuple[float, ...] | str, bool]


def _product_loadings(shape: np.ndarray) -> np.ndarray | None:
    off_diagonal = shape.copy()
    np.fill_diagonal(off_diagonal, 0)
    i, j = np.unravel_index(np.abs(off_diagonal).argmax(), shape.shape)
    pair = off_diagonal[i, j]
    loadings = np.zeros(len(shape))
    if pair == 0:
        return loadings
    k = np.abs(off_diagonal[i] * off_diagonal[j]).argmax()
    if off_diagonal[i, k] * off_diagonal[j, k] == 0:
        loadings[i] = math.sqrt(abs(pair))
        loadings[j] = pair / loadings[i]
    else:
        square = pair * off_diagonal[i, k] / off_diagonal[j, k]
        if not 0 < square < (1 - _UNIT_TOLERANCE) ** 2:
            return None
        pivot = math.sqrt(square)
        loadings = off_diagonal[i] / pivot
        loadings[i] = pivot
    residual = shape - np.outer(loadings, loadings)
    np.fill_diagonal(residual, 0)
    if np.abs(loadings).max() >= 1 - _UNIT_TOLERANCE:
        return None
    return loadings if np.abs(residual).max() <= _PRODUCT_TOLERANCE else None


@lru_cache(maxsize=8)
def _legendre_rule(order: int) -> tuple[np.ndarray, np.ndarray]:
    return roots_legendre(order)


def _quadrature(low: np.ndarray, high: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    nodes, weights = _legendre_rule(order)
    half_width = (high - low)[..., None] / 2
    return (high + low)[..., None] / 2 + half_width * nodes, half_width * weights


def _conditional_probability(
    limit: np.ndarray,
    mean: np.ndarray,
    sd: np.ndarray,
    counts: np.ndarray,
    one_sided: bool,
) -> np.ndarray:
    probability = ndtr((limit - mean) / sd)
    if not one_sided:
        probability -= ndtr((-limit - mean) / sd)
    return np.prod(probability**counts, axis=-1)


def _normal_probability(
    limits: np.ndarray, loadings: np.ndarray, counts: np.ndarray, one_sided: bool, order: int
) -> np.ndarray:
    low = -10.0 if one_sided else 0.0
    high = 10.0
    symmetry = 1 if one_sided else 2
    sd = np.sqrt(1 - loadings**2)
    steep = np.abs(loadings) > 0.85
    panels = np.linspace(low, high, 11)
    if not steep.any():
        z, weights = _quadrature(panels[:-1], panels[1:], order // 4)
        z, weights = z.ravel(), weights.ravel()
        integrand = _conditional_probability(
            limits[:, None, None], z[:, None] * loadings, sd, counts, one_sided
        )
        return integrand @ (symmetry * weights * norm.pdf(z))

    # Near-unit loadings can change the CDF across a region narrower than a global node spacing.
    widths = 9 * sd[steep] / np.abs(loadings[steep])
    probabilities = []
    for limit in limits:
        centers = limit / loadings[steep]
        edges = np.sort(np.clip(np.r_[panels, centers - widths, centers + widths], low, high))
        edges = np.unique(edges)
        z, weights = _quadrature(edges[:-1], edges[1:], order // 2)
        integrand = _conditional_probability(limit, z[..., None] * loadings, sd, counts, one_sided)
        probabilities.append(symmetry * np.sum(weights * norm.pdf(z) * integrand))
    return np.array(probabilities)


@lru_cache(maxsize=256)
def _product_critical(
    key: tuple[float, ...], df: int, alpha: float, *, one_sided: bool, order: int = 128
) -> float:
    loadings, counts = np.unique(key, return_counts=True)
    mode = math.sqrt(df - 1)
    root_df = math.sqrt(df)

    def difference(critical: float) -> float:
        cutoff = 12 * root_df / max(abs(critical), 1e-12)
        high = min(mode + 10, cutoff)
        low = min(max(0, mode - 10), high)
        r, weights = _quadrature(np.asarray(low), np.asarray(high), order)
        probability = _normal_probability(
            critical * r / root_df, loadings, counts, one_sided, order
        )
        density_weights = weights * chi.pdf(r, df)
        if critical >= 0:
            return alpha - float((1 - probability) @ density_weights)
        return float(probability @ density_weights) - (1 - alpha)

    tails = 1 if one_sided else 2
    return brentq(
        difference,
        float(t.isf(alpha, df)) - 1e-8 if one_sided else 0.0,
        float(t.isf(alpha / (tails * len(key)), df)),
        xtol=1e-10,
    )


def _eigen_loadings(shape: np.ndarray) -> np.ndarray:
    eigenvalues, vectors = np.linalg.eigh(shape)
    kept = eigenvalues > _UNIT_TOLERANCE * eigenvalues.max()
    return vectors[:, kept] * np.sqrt(eigenvalues[kept])


def _simulation_chunks(loadings: np.ndarray, df: int) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    sobol = qmc.Sobol(d=loadings.shape[1] + 1, scramble=True, seed=0)
    for _ in range(_SIMULATION_DRAWS // _DRAW_CHUNK):
        draws = sobol.random(_DRAW_CHUNK)
        statistics = ndtri(draws[:, :-1]) @ loadings.T
        scale = np.sqrt(chi2.ppf(draws[:, -1], df) / df)
        yield statistics, scale


def _simulated_critical(loadings: np.ndarray, df: int, target: float, one_sided: bool) -> float:
    maxima = np.empty(_SIMULATION_DRAWS)
    for index, (statistics, scale) in enumerate(_simulation_chunks(loadings, df)):
        maxima[index * _DRAW_CHUNK : (index + 1) * _DRAW_CHUNK] = (
            statistics if one_sided else abs(statistics)
        ).max(axis=1) / scale
    return float(np.quantile(maxima, target))


def _simulated_best_criticals(
    rows: np.ndarray, controls: Sequence[int], df: int, target: float
) -> np.ndarray:
    sd = np.linalg.norm(rows, axis=1)
    standardized = rows / sd[:, None]
    loadings = _eigen_loadings(standardized @ standardized.T) * sd[:, None]
    errors = cdist(rows, rows)
    opponents = [np.flatnonzero(errors[i] > 0) for i in controls]
    inverse_errors = [1 / errors[i, rivals] for i, rivals in zip(controls, opponents, strict=True)]

    # At the Effects test level, the order statistics in the upper tail fit in one draw chunk.
    position = (_SIMULATION_DRAWS - 1) * target
    fraction = position % 1
    tail = np.full((len(controls), _DRAW_CHUNK + _SIMULATION_DRAWS - int(position)), -np.inf)
    for means, scale in _simulation_chunks(loadings, df):
        means /= scale[:, None]
        for output, i, rivals, inverse in zip(
            tail, controls, opponents, inverse_errors, strict=True
        ):
            output[:_DRAW_CHUNK] = ((means[:, rivals] - means[:, [i]]) * inverse).max(axis=1)
        tail.partition(_DRAW_CHUNK, axis=1)
    if not fraction:
        return tail[:, _DRAW_CHUNK]
    tail.partition((_DRAW_CHUNK, _DRAW_CHUNK + 1), axis=1)
    lower, upper = tail[:, _DRAW_CHUNK : _DRAW_CHUNK + 2].T
    return lower + fraction * (upper - lower)


def _integrated_critical(shape: np.ndarray, df: int, alpha: float, *, one_sided: bool) -> float:
    size = len(shape)
    target = 1 - alpha

    def difference(critical: float) -> float:
        return (
            float(
                multivariate_t.cdf(
                    np.full(size, critical),
                    shape=shape,
                    df=df,
                    allow_singular=True,
                    lower_limit=None if one_sided else np.full(size, -critical),
                    maxpts=50_000,
                    random_state=0,
                )
            )
            - target
        )

    lower = float(t.ppf(target / 2, df)) if one_sided else 0.0
    tails = 1 if one_sided else 2
    return brentq(difference, lower, float(t.isf(alpha / (tails * size), df)), xtol=1e-6)


def _analytic_family(shape: np.ndarray, one_sided: bool) -> CriticalFamily | None:
    if not len(shape):
        return (0, one_sided)
    if np.allclose(np.abs(shape), 1, rtol=0, atol=_UNIT_TOLERANCE):
        return (1 if one_sided and np.all(shape > 0) else 2, one_sided)
    loadings = _product_loadings(shape)
    if loadings is None:
        return None
    if not one_sided:
        loadings = np.abs(loadings)
    return (tuple(np.sort(np.round(loadings, 14))), one_sided)


def _simulation_cost(work_per_draw: int) -> int:
    return 256 + work_per_draw


class ComparisonCriticals:
    """Collect one response's families and compute their critical values after admission."""

    def __init__(self, df: int, alpha: float) -> None:
        self.df = df
        self.alpha = alpha
        self._budget = _FALLBACK_BUDGET
        self._fallback: dict[CriticalFamily, tuple[np.ndarray, bool]] = {}
        self._critical: dict[CriticalFamily, float] = {}

    def _reserve(self, cost: int) -> bool:
        if cost > self._budget:
            return False
        self._budget -= cost
        return True

    def admit(self, shape: np.ndarray, *, one_sided: bool) -> CriticalFamily | None:
        """Return a family key, or None if it would exceed the response budget."""
        analytic = _analytic_family(shape, one_sided)
        if analytic is not None:
            return analytic

        rounded = np.round(shape, 14)
        rounded[rounded == 0] = 0
        family = (sha256_hex(rounded.tobytes()), one_sided)
        if family not in self._fallback:
            size = len(shape)
            loadings = _eigen_loadings(rounded)
            rank = loadings.shape[1]
            simulate = rank < size or size > _INTEGRATION_LIMIT
            cost = _simulation_cost(size * rank) if simulate else 400 + 48 * size
            if not self._reserve(cost):
                return None
            self._fallback[family] = (loadings if simulate else rounded, simulate)
        return family

    def admit_hsu(self, shapes: Iterable[np.ndarray]) -> list[CriticalFamily | None] | None:
        """Reserve one simulation when any control family needs it."""
        families = [_analytic_family(shape, True) for shape in shapes]
        if None in families and not self._reserve(_simulation_cost(len(families) ** 2)):
            return None
        return families

    def hsu_criticals(
        self, families: Sequence[CriticalFamily | None], rows: np.ndarray
    ) -> list[float]:
        """Use one set of level-mean draws for the individual controls requiring simulation."""
        controls = [i for i, family in enumerate(families) if family is None]
        simulated = iter(
            _simulated_best_criticals(rows, controls, self.df, 1 - self.alpha) if controls else ()
        )
        return [
            float(next(simulated)) if family is None else self.critical(family)
            for family in families
        ]

    def critical(self, family: CriticalFamily) -> float:
        """Return the critical value for an admitted family."""
        if family not in self._critical:
            key, one_sided = family
            if isinstance(key, int):
                value = float(t.isf(self.alpha / key, self.df)) if key else 0.0
            elif isinstance(key, str):
                matrix, simulate = self._fallback[family]
                value = (
                    _simulated_critical(matrix, self.df, 1 - self.alpha, one_sided)
                    if simulate
                    else _integrated_critical(matrix, self.df, self.alpha, one_sided=one_sided)
                )
            else:
                value = _product_critical(key, self.df, self.alpha, one_sided=one_sided)
            self._critical[family] = value
        return self._critical[family]
