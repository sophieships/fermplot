"""Dunnett and Hsu critical values for common-control contrast families."""

import math
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from threading import Lock

import numpy as np
from scipy.optimize import brentq
from scipy.spatial.distance import cdist
from scipy.special import ndtr, ndtri, roots_legendre
from scipy.stats import chi, chi2, multivariate_t, norm, qmc, studentized_range, t

from app.core.digests import sha256_hex

_RESPONSE_BUDGET = 3600
_READ_BUDGET = 10_800
_INTEGRATION_LIMIT = 7
_SIMULATION_DRAWS = 2**18
_DRAW_CHUNK = 2**14
_DRAW_ELEMENTS = 2**21
_PRODUCT_TOLERANCE = 1e-10
_UNIT_TOLERANCE = 1e-12

type CriticalFamily = tuple[int | tuple[float, ...] | str, bool]
type _CacheKey = tuple[CriticalFamily, int, float]
type _FallbackValue = float | tuple[float, ...]

_fallback_cache: OrderedDict[_CacheKey, _FallbackValue] = OrderedDict()
_cache_lock = Lock()


@dataclass(slots=True)
class ComparisonBudget:
    """Work already admitted by one Effects read."""

    remaining: int = _READ_BUDGET
    families: set[_CacheKey] = field(default_factory=set)
    values: dict[_CacheKey, _FallbackValue] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HsuFamilies:
    """Control keys and an optional simulation shared by the remaining controls."""

    controls: tuple[CriticalFamily | None, ...]
    simulation: CriticalFamily | None = None


def _cached_fallback(key: _CacheKey, compute: Callable[[], _FallbackValue]) -> _FallbackValue:
    with _cache_lock:
        if key in _fallback_cache:
            _fallback_cache.move_to_end(key)
            return _fallback_cache[key]
    value = compute()
    with _cache_lock:
        _fallback_cache[key] = value
        _fallback_cache.move_to_end(key)
        if len(_fallback_cache) > 256:
            _fallback_cache.popitem(last=False)
    return value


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
    probability = (limit - mean) / sd
    ndtr(probability, out=probability)
    if not one_sided:
        probability -= ndtr((-limit - mean) / sd)
    repeated = counts > 1
    if repeated.any():
        probability[..., repeated] **= counts[repeated]
    return np.prod(probability, axis=-1)


def _steep_grid(
    loadings: np.ndarray, sd: np.ndarray, one_sided: bool
) -> tuple[np.ndarray, np.ndarray]:
    steep = np.abs(loadings) > 0.85
    if not steep.any():
        return np.empty(0), np.empty(0)
    # A transition at limit / loading is within a few of its own widths of ±limit.
    width = float(np.min(sd[steep] / np.abs(loadings[steep])))
    steps = width * 4.0 ** np.arange(1 + math.ceil(math.log(2 / width, 4)))
    signs = np.unique(np.sign(loadings[steep])) if one_sided else np.ones(1)
    return np.r_[-steps[::-1], 0, steps], signs


def _normal_probability(
    limits: np.ndarray,
    loadings: np.ndarray,
    sd: np.ndarray,
    counts: np.ndarray,
    grid: tuple[np.ndarray, np.ndarray],
    one_sided: bool,
    order: int,
) -> np.ndarray:
    low = -10.0 if one_sided else 0.0
    high = 10.0
    symmetry = 1 if one_sided else 2
    panels = np.broadcast_to(np.linspace(low, high, 11), (len(limits), 11))
    offsets, signs = grid
    if signs.size:
        centers = limits[:, None, None] * signs[None, :, None]
        edges = np.clip((centers + offsets).reshape(len(limits), -1), low, high)
        panels = np.sort(np.column_stack((panels, edges)), axis=1)
    z, weights = _quadrature(panels[:, :-1], panels[:, 1:], order // 8)
    z, weights = z.reshape(len(limits), -1), weights.reshape(len(limits), -1)
    probability = np.ones_like(z)
    batch_size = max(1, 2**21 // z.size)
    for start in range(0, len(loadings), batch_size):
        batch = slice(start, start + batch_size)
        probability *= _conditional_probability(
            limits[:, None, None],
            z[..., None] * loadings[batch],
            sd[batch],
            counts[batch],
            one_sided,
        )
    return symmetry * np.sum(probability * weights * norm.pdf(z), axis=1)


@lru_cache(maxsize=256)
def _product_critical(
    key: tuple[float, ...], df: int, alpha: float, *, one_sided: bool, order: int = 128
) -> float:
    loadings, counts = np.unique(key if one_sided else np.abs(key), return_counts=True)
    sd = np.sqrt(1 - loadings**2)
    grid = _steep_grid(loadings, sd, one_sided)
    mode = math.sqrt(df - 1)
    root_df = math.sqrt(df)

    def difference(critical: float) -> float:
        cutoff = 12 * root_df / max(abs(critical), 1e-12)
        high = min(mode + 10, cutoff)
        low = min(max(0, mode - 10), high)
        r, weights = _quadrature(np.asarray(low), np.asarray(high), order if df < 5 else order // 2)
        probability = _normal_probability(
            critical * r / root_df, loadings, sd, counts, grid, one_sided, order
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


def _simulated_critical(loadings: np.ndarray, df: int, target: float, one_sided: bool) -> float:
    maxima = np.empty(_SIMULATION_DRAWS)
    chunk = _draw_chunk(len(loadings))
    for index, (statistics, scale) in enumerate(_simulation_chunks(loadings, df, chunk)):
        if not one_sided:
            np.abs(statistics, out=statistics)
        maxima[index * chunk : (index + 1) * chunk] = statistics.max(axis=1) / scale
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


def _product_cost(key: tuple[float, ...], df: int, one_sided: bool) -> int:
    loadings = np.unique(key)
    offsets, signs = _steep_grid(loadings, np.sqrt(1 - loadings**2), one_sided)
    work = len(loadings) * (10 + offsets.size * signs.size) * (2 if df < 5 else 1)
    return 4 + math.ceil(work * (1 if one_sided else 2) / 6)


class ComparisonCriticals:
    """Collect one response's families and compute their critical values after admission."""

    def __init__(self, df: int, alpha: float, budget: ComparisonBudget | None = None) -> None:
        self.df = df
        self.alpha = alpha
        self._budget = budget if budget is not None else ComparisonBudget()
        self._cost = 0
        self._spent = 0
        self._read_unbounded = False
        self._admitted: set[_CacheKey] = set()
        self._fallback: dict[CriticalFamily, tuple[np.ndarray, bool]] = {}
        self._shared: dict[CriticalFamily, tuple[np.ndarray, list[int]]] = {}

    def _key(self, family: CriticalFamily) -> _CacheKey:
        return family, self.df, self.alpha

    def _read_value(
        self,
        family: CriticalFamily,
        compute: Callable[[], _FallbackValue],
        *,
        fallback: bool = False,
    ) -> _FallbackValue:
        key = self._key(family)
        values = self._budget.values
        if key not in values:
            values[key] = _cached_fallback(key, compute) if fallback else compute()
        return values[key]

    def _reserve(self, family: CriticalFamily, cost: int) -> bool:
        key = self._key(family)
        if key in self._admitted:
            return True
        if self._cost + cost > _RESPONSE_BUDGET:
            return False
        charged = key not in self._budget.families
        if charged and not self._read_unbounded and self._spent + cost > self._budget.remaining:
            return False
        self._cost += cost
        self._spent += cost if charged else 0
        self._admitted.add(key)
        return True

    def _fits_response(self, trial: Callable[[], bool]) -> bool:
        state = self._cost, self._spent, set(self._admitted), dict(self._fallback)
        self._read_unbounded = True
        try:
            return trial()
        finally:
            self._read_unbounded = False
            self._cost, self._spent, self._admitted, self._fallback = state

    def charge_response(self) -> None:
        """Charge a response only after all its families have been admitted."""
        self._budget.remaining -= self._spent
        self._budget.families.update(self._admitted)

    def admit_tukey(self, count: int) -> bool:
        """Reserve the studentized range calculation for this number of levels."""
        return self._reserve((f"tukey:{count}", False), 400)

    def tukey_critical(self, count: int) -> float:
        """Return the admitted studentized range critical value."""
        value = self._read_value(
            (f"tukey:{count}", False),
            lambda: float(studentized_range.ppf(1 - self.alpha, count, self.df)) / math.sqrt(2),
            fallback=True,
        )
        assert isinstance(value, float)
        return value

    def _reserve_analytic(self, family: CriticalFamily) -> bool:
        key, one_sided = family
        cost = _product_cost(key, self.df, one_sided) if isinstance(key, tuple) else 1
        return self._reserve(family, cost)

    def admit(self, shape: np.ndarray, *, one_sided: bool) -> CriticalFamily | None:
        """Return a family key, or None if it would exceed the response budget."""
        analytic = _analytic_family(shape, one_sided)
        if analytic is not None:
            return analytic if self._reserve_analytic(analytic) else None

        rounded = np.round(shape, 14)
        rounded[rounded == 0] = 0
        family = (sha256_hex(rounded.tobytes()), one_sided)
        if family not in self._fallback:
            size = len(shape)
            loadings = _eigen_loadings(rounded)
            rank = loadings.shape[1]
            simulate = rank < size or size > _INTEGRATION_LIMIT
            cost = _simulation_cost(size * rank) if simulate else 250 + 28 * size
            if not self._reserve(family, cost):
                return None
            self._fallback[family] = (loadings if simulate else rounded, simulate)
        return family

    def admit_hsu(self, shapes: Iterable[np.ndarray], rows: np.ndarray) -> HsuFamilies | None:
        """Integrate each small control family the response can afford, else share a simulation."""
        shapes = list(shapes)
        integrate = len(rows) - 1 <= _INTEGRATION_LIMIT and self._fits_response(
            lambda: all(self.admit(shape, one_sided=True) is not None for shape in shapes)
        )
        families = []
        for shape in shapes:
            if integrate:
                family = self.admit(shape, one_sided=True)
                if family is None:
                    return None
            else:
                family = _analytic_family(shape, True)
                if family is not None and not self._reserve_analytic(family):
                    return None
            families.append(family)
        controls = [i for i, family in enumerate(families) if family is None]
        if not controls:
            return HsuFamilies(tuple(families))
        digest = sha256_hex(rows.tobytes() + np.asarray(controls, dtype=np.int64).tobytes())
        shared = (f"hsu:{rows.shape}:{digest}", True)
        if not self._reserve(shared, _simulation_cost(len(rows) ** 2)):
            return None
        self._shared[shared] = (rows, controls)
        return HsuFamilies(tuple(families), shared)

    def hsu_criticals(self, families: HsuFamilies) -> list[float]:
        """Calculate the admitted control critical values in level order."""
        simulations: _FallbackValue = ()
        if families.simulation is not None:
            rows, controls = self._shared[families.simulation]
            simulations = self._read_value(
                families.simulation,
                lambda: tuple(_simulated_best_criticals(rows, controls, self.df, 1 - self.alpha)),
                fallback=True,
            )
        assert isinstance(simulations, tuple)
        simulated = iter(simulations)
        return [
            next(simulated) if family is None else self.critical(family)
            for family in families.controls
        ]

    def critical(self, family: CriticalFamily) -> float:
        """Return the critical value for an admitted family."""
        key, one_sided = family
        if isinstance(key, int):
            value = self._read_value(
                family, lambda: float(t.isf(self.alpha / key, self.df)) if key else 0.0
            )
        elif isinstance(key, str):
            matrix, simulate = self._fallback[family]
            value = self._read_value(
                family,
                lambda: (
                    _simulated_critical(matrix, self.df, 1 - self.alpha, one_sided)
                    if simulate
                    else _integrated_critical(matrix, self.df, self.alpha, one_sided=one_sided)
                ),
                fallback=True,
            )
        else:
            value = self._read_value(
                family, lambda: _product_critical(key, self.df, self.alpha, one_sided=one_sided)
            )
        assert isinstance(value, float)
        return value
