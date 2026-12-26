"""Dunnett and Hsu critical values for common-control contrast families."""

import math
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import NamedTuple

import numpy as np
from scipy.optimize import brentq
from scipy.sparse.csgraph import connected_components
from scipy.special import ndtr
from scipy.stats import norm, studentized_range, t

from app.core.digests import sha256_hex
from app.services.effects.fit.comparison_integration import (
    bonferroni_upper,
    chi_rule,
    integrated_critical,
    normal_rule,
    steep_grid,
)
from app.services.effects.fit.comparison_simulation import (
    contrast_spectrum,
    simulated_best_criticals,
    simulated_critical,
)

_RESPONSE_COMPARISON_BUDGET = 3_600
_INTEGRATION_LIMIT = 7
_PRODUCT_TOLERANCE = 1e-10
_UNIT_TOLERANCE = 1e-12

type _Product = tuple[float, ...]
type CriticalFamily = tuple[int | _Product | str, bool]
type _CacheKey = tuple[CriticalFamily, int, float]
type _FallbackValue = float | tuple[float, ...]
type ComparisonValueCache = dict[_CacheKey, _FallbackValue]

_fallback_cache: OrderedDict[_CacheKey, _FallbackValue] = OrderedDict()
_cache_lock = Lock()


@dataclass(frozen=True, slots=True)
class HsuFamilies:
    """Control keys and an optional simulation shared by the remaining controls."""

    controls: tuple[CriticalFamily | None, ...]
    simulation: CriticalFamily | None = None


class _Fallback(NamedTuple):
    matrix: np.ndarray
    simulate: bool
    cost: int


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


def _product_key(shape: np.ndarray, one_sided: bool) -> _Product | None:
    loadings = _product_loadings(shape)
    if loadings is None:
        return None
    return tuple(np.sort(np.round(loadings if one_sided else np.abs(loadings), 14)))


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


def _normal_probability(
    limits: np.ndarray,
    loadings: np.ndarray,
    sd: np.ndarray,
    counts: np.ndarray,
    grid: tuple[np.ndarray, np.ndarray],
    one_sided: bool,
    order: int,
) -> np.ndarray:
    z, weights = normal_rule(limits, grid, one_sided, order // 8)
    symmetry = 1 if one_sided else 2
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
    key: tuple[_Product, ...], df: int, alpha: float, *, one_sided: bool, order: int = 128
) -> float:
    groups = []
    for group in key:
        loadings, counts = np.unique(group, return_counts=True)
        sd = np.sqrt(1 - loadings**2)
        groups.append((loadings, sd, counts, steep_grid(loadings, sd, one_sided)))

    def difference(critical: float) -> float:
        limits, density_weights = chi_rule(critical, df, order if df < 5 else order // 2)
        # The blocks are independent only before dividing by the shared residual scale.
        probability = np.ones_like(limits)
        for group in groups:
            probability *= _normal_probability(limits, *group, one_sided, order)
        if critical >= 0:
            return alpha - float((1 - probability) @ density_weights)
        return float(probability @ density_weights) - (1 - alpha)

    return brentq(
        difference,
        float(t.isf(alpha, df)) - 1e-8 if one_sided else 0.0,
        bonferroni_upper(sum(map(len, key)), df, alpha, one_sided),
        xtol=1e-10,
    )


def _independent_products(shape: np.ndarray, one_sided: bool) -> tuple[_Product, ...] | None:
    """Find independent groups of normal numerators with one common normal per group."""
    count, labels = connected_components(shape != 0, directed=False)
    if count == 1:
        return None
    groups = []
    for i in range(count):
        mask = labels == i
        key = _product_key(shape[np.ix_(mask, mask)], one_sided)
        if key is None:
            return None
        groups.append(key)
    return tuple(sorted(groups))


def _analytic_family(shape: np.ndarray, one_sided: bool) -> CriticalFamily | None:
    if not len(shape):
        return (0, one_sided)
    if np.allclose(np.abs(shape), 1, rtol=0, atol=_UNIT_TOLERANCE):
        return (1 if one_sided and np.all(shape > 0) else 2, one_sided)
    # Nearly opposite contrasts can make the product integral miss the small overlap.
    if len(shape) == 2:
        return None
    key = _product_key(shape, one_sided)
    return (key, one_sided) if key is not None else None


def _simulation_cost(work_per_draw: int) -> int:
    return 256 + work_per_draw


def _matrix_family(shape: np.ndarray, one_sided: bool) -> tuple[CriticalFamily, np.ndarray]:
    rounded = np.round(shape, 14)
    rounded[rounded == 0] = 0
    return (sha256_hex(rounded.tobytes()), one_sided), rounded


def _fallback_method(rounded: np.ndarray, one_sided: bool) -> _Fallback:
    size = len(rounded)
    loadings, _ = contrast_spectrum(rounded)
    rank = loadings.shape[1]
    if rank <= 2:
        directions = size if one_sided else 2 * size
        cost = 2 + math.ceil(directions / 16) + size**3 // 1_000_000
        return _Fallback(loadings, False, cost)
    if size == 3:
        return _Fallback(rounded, False, 3 if one_sided else 4)
    if rank < size or size > _INTEGRATION_LIMIT:
        return _Fallback(loadings, True, _simulation_cost(size * rank))
    if size == 4:
        return _Fallback(rounded, False, 100 if one_sided else 180)
    if size == 5 and one_sided:
        return _Fallback(rounded, False, 180)
    return _Fallback(rounded, False, 250 + 28 * size)


def _fallback_critical(method: _Fallback, df: int, alpha: float, one_sided: bool) -> float:
    matrix = method.matrix
    if method.simulate:
        return simulated_critical(matrix, df, 1 - alpha, one_sided)
    # Factor after admission so the numerical shortcut cannot change which Hsu controls share draws.
    if matrix.shape in ((6, 6), (7, 7)):
        groups = _independent_products(matrix, one_sided)
        if groups is not None:
            return _product_critical(groups, df, alpha, one_sided=one_sided)
    return integrated_critical(matrix, df, alpha, one_sided=one_sided)


def _product_cost(key: _Product, df: int, one_sided: bool) -> int:
    loadings = np.unique(key)
    offsets, signs = steep_grid(loadings, np.sqrt(1 - loadings**2), one_sided)
    work = len(loadings) * (10 + offsets.size * signs.size) * (2 if df < 5 else 1)
    return 4 + math.ceil(work * (1 if one_sided else 2) / 6)


class ComparisonCriticals:
    """Collect one response's families and compute their critical values after admission."""

    def __init__(
        self, df: int, alpha: float, value_cache: ComparisonValueCache | None = None
    ) -> None:
        self.df = df
        self.alpha = alpha
        self._values = value_cache if value_cache is not None else {}
        self._cost = 0
        self._admitted: set[CriticalFamily] = set()
        self._fallback: dict[CriticalFamily, _Fallback] = {}
        self._shared: dict[CriticalFamily, tuple[np.ndarray, list[int]]] = {}

    def _read_value(
        self,
        family: CriticalFamily,
        compute: Callable[[], _FallbackValue],
        *,
        fallback: bool = False,
    ) -> _FallbackValue:
        key = family, self.df, self.alpha
        if key not in self._values:
            self._values[key] = _cached_fallback(key, compute) if fallback else compute()
        return self._values[key]

    def _reserve(self, family: CriticalFamily, cost: int) -> bool:
        if family in self._admitted:
            return True
        if self._cost + cost > _RESPONSE_COMPARISON_BUDGET:
            return False
        self._cost += cost
        self._admitted.add(family)
        return True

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

        family, rounded = _matrix_family(shape, one_sided)
        if family not in self._fallback:
            method = _fallback_method(rounded, one_sided)
            if not self._reserve(family, method.cost):
                return None
            self._fallback[family] = method
        return family

    def admit_hsu(self, shapes: Iterable[np.ndarray], rows: np.ndarray) -> HsuFamilies | None:
        """Reserve individual families when feasible, else share a simulation across controls."""
        families: list[CriticalFamily | None] = []
        controls = []
        pending: dict[CriticalFamily, _Fallback] = {}
        cost = 0
        shared_cost = _simulation_cost(len(rows) ** 2)
        share = False
        for i, shape in enumerate(shapes):
            family = _analytic_family(shape, True)
            if family is not None:
                if not self._reserve_analytic(family):
                    return None
            else:
                controls.append(i)
                if not share:
                    family, rounded = _matrix_family(shape, True)
                    if family not in self._fallback and family not in pending:
                        method = _fallback_method(rounded, True)
                        pending[family] = method
                        cost += method.cost
                        share = len(rows) - 1 > _INTEGRATION_LIMIT and method.simulate
            families.append(family)
            # Stop decomposing matrices as soon as the individual plan cannot fit.
            share = share or self._cost + cost > _RESPONSE_COMPARISON_BUDGET
            if share and shared_cost > _RESPONSE_COMPARISON_BUDGET:
                return None
        if not share:
            self._cost += cost
            self._admitted.update(pending)
            self._fallback.update(pending)
            return HsuFamilies(tuple(families))
        for i in controls:
            families[i] = None
        digest = sha256_hex(rows.tobytes() + np.asarray(controls, dtype=np.int64).tobytes())
        shared = (f"hsu:{rows.shape}:{digest}", True)
        if not self._reserve(shared, shared_cost):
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
                lambda: tuple(simulated_best_criticals(rows, controls, self.df, 1 - self.alpha)),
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
            method = self._fallback[family]
            value = self._read_value(
                family,
                lambda: _fallback_critical(method, self.df, self.alpha, one_sided),
                fallback=True,
            )
        else:
            value = self._read_value(
                family, lambda: _product_critical((key,), self.df, self.alpha, one_sided=one_sided)
            )
        assert isinstance(value, float)
        return value
