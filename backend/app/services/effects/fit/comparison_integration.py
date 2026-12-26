"""Numerical integration of common-control comparison probabilities."""

import math
from collections.abc import Callable, Iterator
from functools import lru_cache
from itertools import combinations
from typing import NamedTuple

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import brentq
from scipy.special import ndtr, roots_hermitenorm, roots_legendre, stdtr
from scipy.stats import chi, multivariate_t, norm, t

from app.services.effects.fit.comparison_simulation import contrast_spectrum, simulated_critical

_ANGULAR_ORDER = 128


@lru_cache(maxsize=8)
def _legendre_rule(order: int) -> tuple[np.ndarray, np.ndarray]:
    return roots_legendre(order)


def gauss_legendre(low: np.ndarray, high: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """Return quadrature nodes and weights for each interval along a new final axis."""
    nodes, weights = _legendre_rule(order)
    half_width = (high - low)[..., None] / 2
    return (high + low)[..., None] / 2 + half_width * nodes, half_width * weights


def _planar_tail(angles: np.ndarray, df: int, one_sided: bool) -> Callable[[float], float]:
    """Return the maximum-t tail over unit directions on a circle."""
    if not one_sided:
        angles = np.concatenate((angles, angles + math.pi))
    angles = np.sort(angles % math.tau)
    half_gaps = np.diff(angles, append=angles[0] + math.tau) / 2
    end = np.minimum(half_gaps, math.pi / 2)
    theta, weights = gauss_legendre(np.zeros_like(end), end, _ANGULAR_ORDER)
    scale = df * np.cos(theta) ** 2

    def tail(critical: float) -> float:
        if critical < 0:
            # The maximum can be negative only in the part of a gap beyond a right angle.
            gap = float(half_gaps.max()) - math.pi / 2
            if gap <= 0:
                return 1.0
            phi, w = gauss_legendre(np.asarray(0.0), np.asarray(gap), _ANGULAR_ORDER)
            probability = np.exp(-df / 2 * np.log1p(critical**2 / (df * np.sin(phi) ** 2)))
            return 1 - float(w @ probability) / math.pi
        probability = np.exp(-df / 2 * np.log1p(critical**2 / scale))
        return float(np.sum(weights * probability)) / math.pi

    return tail


def _trivariate_tail(shape: np.ndarray, df: int, one_sided: bool) -> Callable[[float], float]:
    """Return the maximum-t tail by integrating Plackett's identity from a planar family."""
    r, x, y = sorted(shape[np.triu_indices(3, 1)], key=abs, reverse=True)
    a, b = math.acos(x), math.acos(y)
    span = math.sqrt((1 - x**2) * (1 - y**2))
    sign = 1 if r >= x * y else -1
    planar = _planar_tail(np.array([0, a, sign * b]), df, one_sided)

    # The conditional variance can change rapidly near the planar endpoint.
    # Concentrate nodes there by raising the fraction of the angular sweep to the fourth power.
    limit = math.acos(min(1, abs(r - x * y) / span))
    u, weights = gauss_legendre(np.asarray(0.0), np.asarray(1.0), _ANGULAR_ORDER)
    angle = limit * u**4
    near = 2 * span * np.sin(angle / 2) ** 2
    far = 2 * span - near
    # Form 1 ± correlation without cancellation at coincident or opposite directions.
    minus = 2 * math.sin((a - b) / 2) ** 2 + (near if sign > 0 else far)
    plus = 2 * math.cos((a + b) / 2) ** 2 + (far if sign > 0 else near)
    # The conditional SD also gives |dr/dθ| / √(1 − r²) in Plackett's integral.
    sd = span * np.sin(angle) / np.sqrt(minus * plus)
    weights *= sign * sd * 4 * limit * u**3 / math.tau

    def boundary(critical: float, denominator: np.ndarray, total: float) -> float:
        ratio = 2 * critical**2 / (df * denominator)
        z = critical / (sd * np.sqrt(1 + ratio))
        mean = total / denominator
        probability = stdtr(df, z * (1 - mean))
        if not one_sided:
            probability = 2 * (probability - stdtr(df, z * (-1 - mean)))
        return float(weights @ (np.exp(-df / 2 * np.log1p(ratio)) * probability))

    def tail(critical: float) -> float:
        result = planar(critical) + boundary(critical, plus, x + y)
        if not one_sided:
            result -= boundary(critical, minus, x - y)
        return result

    return tail


class _Rectangles(NamedTuple):
    correlation: np.ndarray
    bounds: tuple[np.ndarray, ...]
    weight: np.ndarray
    quadratic: np.ndarray


def chi_rule(critical: float, df: int, order: int) -> tuple[np.ndarray, np.ndarray]:
    """Return normal cutoffs and chi weights for a common t denominator."""
    root_df = math.sqrt(df)
    mode = math.sqrt(df - 1)
    high = min(mode + 10, 12 * root_df / max(abs(critical), 1e-12))
    low = min(max(0, mode - 10), high)
    radius, weights = gauss_legendre(np.asarray(low), np.asarray(high), order)
    return critical * radius / root_df, weights * chi.pdf(radius, df)


def _pair_derivatives(layer: _Rectangles, order: int, *, first: bool) -> Iterator[_Rectangles]:
    """Yield Plackett boundary terms along the path from identity to the fitted matrix."""
    shape, bounds, weight, quadratic = layer
    dimension = shape.shape[-1]
    u, w = gauss_legendre(np.asarray(0.0), np.asarray(1.0), order)
    # Small eigenvalues give steep derivatives near the fitted end of the path.
    power = 6 if first else 4
    gap = u**power
    fraction = 1 - gap
    weights = power * u ** (power - 1) * w / math.tau
    for i, j in combinations(range(dimension), 2):
        r = shape[:, i, j, None]
        if not r.any():
            continue
        plus = (1 + r) - r * gap
        minus = (1 - r) + r * gap
        pair_weight = weight[:, None] * r * weights / np.sqrt(plus * minus)
        others = [k for k in range(dimension) if k != i and k != j]
        total = shape[:, i, others] + shape[:, j, others]
        difference = shape[:, i, others] - shape[:, j, others]

        # Split off the independent variance before forming the Schur complement.
        # Otherwise subtraction can erase the remaining variance near rank loss.
        along = total[:, :, None] * total[:, None, :] / (2 * (1 + r[:, :, None]))
        across = difference[:, :, None] * difference[:, None, :] / (2 * (1 - r[:, :, None]))
        residual = shape[:, others][:, :, others] - along - across
        covariance = (
            gap[:, None, None] * np.eye(len(others))
            + fraction[:, None, None] * residual[:, None]
            + (gap * fraction / plus)[:, :, None, None] * along[:, None]
            + (gap * fraction / minus)[:, :, None, None] * across[:, None]
        )
        sd = np.sqrt(np.diagonal(covariance, axis1=-2, axis2=-1))
        correlation = covariance / sd[..., :, None] / sd[..., None, :]
        count = pair_weight.size
        left = bounds[:1] if first else bounds
        for a, x in enumerate(left):
            for b, y in enumerate(bounds):
                mean = (x[:, i, None] + y[:, j, None]) / 2
                half = (x[:, i, None] - y[:, j, None]) / 2
                shift = fraction[:, None] * (
                    (mean / plus)[..., None] * total[:, None]
                    + (half / minus)[..., None] * difference[:, None]
                )
                conditional = tuple(
                    ((edge[:, None, others] - shift) / sd).reshape(count, len(others))
                    for edge in bounds
                )
                # At the first step, central symmetry pairs opposite corners of the box.
                factor = (1 if a == b else -1) * (len(bounds) if first else 1)
                q = quadratic[:, None] + 2 * (mean**2 / plus + half**2 / minus)
                yield _Rectangles(
                    correlation.reshape(count, len(others), len(others)),
                    conditional,
                    (factor * pair_weight).ravel(),
                    q.ravel(),
                )


def _combine(terms: list[_Rectangles]) -> _Rectangles:
    return _Rectangles(
        np.concatenate([term.correlation for term in terms]),
        tuple(
            np.concatenate(edges) for edges in zip(*(term.bounds for term in terms), strict=True)
        ),
        np.concatenate([term.weight for term in terms]),
        np.concatenate([term.quadratic for term in terms]),
    )


@lru_cache(maxsize=8)
def _angular_cdf(df: int) -> CubicSpline:
    # The final one-dimensional terms repeat at each root step. The angle has a finite
    # domain even when a conditional variance approaches zero.
    angles = np.linspace(-math.pi / 2, math.pi / 2, 4097)
    return CubicSpline(angles, stdtr(df, np.tan(angles)))


def _independent_probability(
    scaled: np.ndarray,
    bounds: tuple[np.ndarray, ...],
    scale: np.ndarray,
    weights: np.ndarray,
    df: int,
) -> np.ndarray:
    dimension = bounds[0].shape[-1]
    if not dimension:
        return np.ones_like(scaled)
    if dimension == 1:
        cdf = _angular_cdf(df)
        probability = cdf(np.arctan(scaled * bounds[0][:, 0]))
        if len(bounds) == 2:
            probability -= cdf(np.arctan(scaled * bounds[1][:, 0]))
        return probability
    limit = scaled[:, None] * scale
    product = np.ones_like(limit)
    for j in range(dimension):
        mass = ndtr(limit * bounds[0][:, j, None])
        if len(bounds) == 2:
            mass -= ndtr(limit * bounds[1][:, j, None])
        product *= mass
    return product @ weights


def _correlation_tail(
    shape: np.ndarray, df: int, one_sided: bool, orders: tuple[int, int]
) -> Callable[[float], float]:
    """Return a maximum-t tail by reducing each correlation derivative by two dimensions."""
    upper = np.ones((1, len(shape)))
    bounds = (upper,) if one_sided else (upper, -upper)
    layers = [_Rectangles(shape[None], bounds, np.ones(1), np.zeros(1))]
    for index, order in enumerate(orders):
        terms = list(_pair_derivatives(layers[-1], order, first=index == 0))
        if not terms:
            break
        layers.append(_combine(terms))

    mode = math.sqrt(df - 1)
    low = max(0.0, mode - 11)
    u, w = gauss_legendre(np.asarray(0.0), np.asarray(1.0), 80)
    # Large conditional cutoffs can concentrate the integrand near zero at small df.
    radius = low + (mode + 11 - low) * u**2
    weights = w * u * chi.pdf(radius, df)
    weights /= weights.sum()
    scale = radius / math.sqrt(df)

    def tail(critical: float) -> float:
        limits, density_weights = chi_rule(critical, df, 96)
        probability = ndtr(limits)
        if not one_sided:
            probability = 2 * probability - 1
        probability **= len(shape)
        result = (
            float((1 - probability) @ density_weights)
            if critical >= 0
            else 1 - float(probability @ density_weights)
        )
        for layer in layers[1:]:
            # Each conditioning step adds a quadratic form to the exponent before
            # integrating the common chi scale. The degrees of freedom stay fixed.
            ratio = critical**2 / df * layer.quadratic
            scaled = critical / np.sqrt(1 + ratio)
            probability = _independent_probability(scaled, layer.bounds, scale, weights, df)
            density = np.exp(-df / 2 * np.log1p(ratio))
            result -= float((layer.weight * density) @ probability)
        return result

    return tail


def _two_factor_loadings(shape: np.ndarray) -> np.ndarray | None:
    """Recover two common normals when the off-diagonal correlations admit them."""
    pairs = combinations(range(len(shape)), 2)
    minors = np.array([a + b for a, b in combinations(pairs, 2) if not set(a).intersection(b)])
    i, j, k, m = minors.T
    determinants = np.abs(shape[i, k] * shape[j, m] - shape[i, m] * shape[j, k])
    gram = shape.copy()
    for row in range(len(shape)):
        # For disjoint pairs I, J spanning the factor plane, G[row,J] G[I,J]⁻¹ G[I,row]
        # gives the missing squared length without using any diagonal of the input.
        scores = np.where((minors == row).any(axis=1), 0, determinants)
        pivot = scores.argmax()
        if scores[pivot] <= 1e-12:
            return None
        left, right = minors[pivot].reshape(2, 2)
        cross = shape[np.ix_(left, right)]
        gram[row, row] = shape[row, right] @ np.linalg.solve(cross, shape[left, row])

    # Pivoting fixes the normal axes even if the two eigenvalues coincide.
    factors = np.empty((len(shape), 2))
    for column in factors.T:
        anchor = gram.diagonal().argmax()
        if gram[anchor, anchor] <= 0:
            return None
        column[:] = gram[:, anchor] / math.sqrt(gram[anchor, anchor])
        gram -= np.outer(column, column)
    return factors if np.max(np.abs(gram)) <= 1e-12 else None


def steep_grid(
    loadings: np.ndarray, sd: np.ndarray, one_sided: bool
) -> tuple[np.ndarray, np.ndarray]:
    """Locate panels around the narrowest conditional normal transition."""
    steep = np.abs(loadings) > 0.85
    if not steep.any():
        return np.empty(0), np.empty(0)
    # A transition at limit / loading is within a few of its own widths of ±limit.
    width = float(np.min(sd[steep] / np.abs(loadings[steep])))
    steps = width * 4.0 ** np.arange(1 + math.ceil(math.log(2 / width, 4)))
    signs = np.unique(np.sign(loadings[steep])) if one_sided else np.ones(1)
    return np.r_[-steps[::-1], 0, steps], signs


def normal_rule(
    limits: np.ndarray, grid: tuple[np.ndarray, np.ndarray], one_sided: bool, order: int
) -> tuple[np.ndarray, np.ndarray]:
    """Return quadrature points for a common normal, split at sharp transitions."""
    low = -10.0 if one_sided else 0.0
    high = 10.0
    panels = np.broadcast_to(np.linspace(low, high, 11), (len(limits), 11))
    offsets, signs = grid
    if signs.size:
        centers = limits[:, None, None] * signs[None, :, None]
        edges = np.clip((centers + offsets).reshape(len(limits), -1), low, high)
        panels = np.sort(np.column_stack((panels, edges)), axis=1)
    z, weights = gauss_legendre(panels[:, :-1], panels[:, 1:], order)
    return z.reshape(len(limits), -1), weights.reshape(len(limits), -1)


def _steep_factor_tail(
    factors: np.ndarray, sd: np.ndarray, df: int, one_sided: bool
) -> Callable[[float], float] | None:
    """Resolve sharp transitions on one normal axis within a fixed panel budget."""
    eigenvalues, axes = np.linalg.eigh(factors.T @ factors)
    if eigenvalues[1] - eigenvalues[0] <= 1e-12:
        return None
    secondary, primary = (factors @ axes).T
    if np.any(np.abs(secondary) > 1.1 * sd) or np.any(np.abs(primary) > 128 * sd):
        return None
    grid = steep_grid(primary, sd, one_sided)
    nodes, weights = roots_hermitenorm(32)
    weights *= (1 if one_sided else 2) / math.sqrt(math.tau)

    def tail(critical: float) -> float:
        limits, density = chi_rule(critical, df, 40)
        z, w = normal_rule(limits, grid, one_sided, 9)
        # Clipping the panel boundaries leaves repeated endpoints with zero mass.
        active = w > 0
        bound = np.broadcast_to(limits[:, None], z.shape)[active]
        z = z[active]
        mass = (w * density[:, None])[active] * norm.pdf(z)
        probability = np.ones((len(z), len(nodes)))
        for a, b, sigma in zip(primary, secondary, sd, strict=True):
            shift = nodes * (b / sigma)
            value = ndtr(((bound - a * z) / sigma)[:, None] - shift)
            if not one_sided:
                value -= ndtr(((-bound - a * z) / sigma)[:, None] - shift)
            probability *= value
        if critical >= 0:
            return float(mass @ ((1 - probability) @ weights))
        return 1 - float(mass @ (probability @ weights))

    return tail


def _two_factor_tail(
    factors: np.ndarray, df: int, one_sided: bool
) -> Callable[[float], float] | None:
    """Condition on two independent normal variates and a common residual scale."""
    variance = np.sum(factors**2, axis=1)
    if variance.max() >= 1:
        return None
    sd = np.sqrt(1 - variance)
    order = 64
    if variance.max() > 0.85**2:
        steep = _steep_factor_tail(factors, sd, df, one_sided)
        if steep is not None or variance.max() > 0.95**2:
            return steep
        # Both axes can have sharp transitions when neither common normal dominates.
        order = 96
    nodes, weights = roots_hermitenorm(order)
    means = nodes[:, None, None] * factors[:, 0] + nodes[None, :, None] * factors[:, 1]
    normal = np.outer(weights, weights).ravel() / math.tau
    if not one_sided:
        normal = 2 * normal[: len(normal) // 2]
    shift = (means.reshape(-1, len(sd))[: len(normal)] / sd).T.copy()

    def tail(critical: float) -> float:
        limits, density_weights = chi_rule(critical, df, 48)
        probability = np.ones((len(limits), len(normal)))
        for offset, sigma in zip(shift, sd, strict=True):
            bound = limits[:, None] / sigma
            mass = ndtr(bound - offset)
            if not one_sided:
                mass -= ndtr(-bound - offset)
            probability *= mass
        if critical >= 0:
            return float(density_weights @ ((1 - probability) @ normal))
        return 1 - float(density_weights @ (probability @ normal))

    return tail


def bonferroni_upper(size: int, df: int, alpha: float, one_sided: bool) -> float:
    """Return an upper bracket for the maximum-t quantile."""
    # Nearly opposite contrasts can attain the union bound to rounding precision.
    tails = 1 if one_sided else 2
    return float(t.isf(alpha / (size * tails), df)) + 1e-8


def integrated_critical(matrix: np.ndarray, df: int, alpha: float, *, one_sided: bool) -> float:
    """Return the maximum-t quantile for planar loadings or a full correlation matrix.

    Args:
        matrix: Loadings for rank one or two, otherwise the correlation matrix.
        df: Residual degrees of freedom.
        alpha: Family tail probability.
        one_sided: Use signed statistics when true and absolute values otherwise.
    """
    if matrix.shape[1] == 1:
        same_sign = np.all(np.signbit(matrix) == np.signbit(matrix[0]))
        return float(t.isf(alpha if one_sided and same_sign else alpha / 2, df))
    size = len(matrix)
    lower = float(t.ppf((1 - alpha) / 2, df)) if one_sided else 0.0
    upper = bonferroni_upper(size, df, alpha, one_sided)
    if matrix.shape[1] <= 3:
        tail = (
            _planar_tail(np.arctan2(matrix[:, 1], matrix[:, 0]), df, one_sided)
            if matrix.shape[1] == 2
            else _trivariate_tail(matrix, df, one_sided)
        )
        return brentq(lambda c: tail(c) - alpha, lower, upper, xtol=1e-12)
    if size <= 5:
        orders = (72, 48) if size == 4 else (48, 24) if one_sided else (40, 20)
        tail = _correlation_tail(matrix, df, one_sided, orders)
        return brentq(lambda c: tail(c) - alpha, lower, upper, xtol=1e-11)
    factors = _two_factor_loadings(matrix) if size in (6, 7) else None
    if factors is not None and (method := _two_factor_tail(factors, df, one_sided)) is not None:
        return brentq(lambda c: method(c) - alpha, lower, upper, xtol=1e-10)

    # SciPy can discard conditional variances below its 1e-10 Cholesky tolerance,
    # even when the omitted directions change the probability at the upper bracket.
    loadings, ratio = contrast_spectrum(matrix)
    if ratio <= 1e-10:
        return simulated_critical(loadings, df, 1 - alpha, one_sided)

    def difference(critical: float) -> float:
        return float(
            multivariate_t.cdf(
                np.full(size, critical),
                shape=matrix,
                df=df,
                allow_singular=True,
                lower_limit=None if one_sided else np.full(size, -critical),
                maxpts=50_000,
                random_state=0,
            )
        ) - (1 - alpha)

    return brentq(difference, lower, upper, xtol=1e-6)
