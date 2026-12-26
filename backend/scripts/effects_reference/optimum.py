"""Grid-seeded constrained extrema of a fitted quadratic."""

from itertools import combinations

import numpy as np
from scipy.optimize import minimize


def polynomial(design, coefficients, context):
    """Extract the constant, linear term, and symmetric quadratic matrix for one category."""
    numeric = design.numeric
    fixed = np.r_[context, np.full(design.block.shape[1], 1 / len(design.block_levels))]
    other = np.setdiff1d(np.arange(len(fixed)), numeric)
    constant, linear, quadratic = (
        0.0,
        np.zeros(len(numeric)),
        np.zeros((len(numeric), len(numeric))),
    )
    for name, powers in design.terms.items():
        powers = np.array(powers)
        weight = coefficients[name] * np.prod(fixed[other] ** powers[other])
        indices = np.repeat(np.arange(len(numeric)), powers[numeric])
        if not len(indices):
            constant += weight
        elif len(indices) == 1:
            linear[indices[0]] += weight
        else:
            i, j = indices
            quadratic[i, j] += weight / 2
            quadratic[j, i] += weight / 2
    return constant, linear, quadratic


def interpolate(value, size):
    """Recover a quadratic from its values on a symmetric stencil."""
    axes = np.eye(size)
    center = value(np.zeros((1, size)))[0]
    plus, minus = value(axes), value(-axes)
    linear = (plus - minus) / 2
    quadratic = np.diag((plus + minus) / 2 - center)
    for i, j in combinations(range(size), 2):
        diagonal = value(np.array([axes[i] + axes[j], axes[i] - axes[j]]))
        quadratic[i, j] = quadratic[j, i] = (diagonal[0] - diagonal[1] - 2 * linear[j]) / 4
    return center, linear, quadratic


def _stationary(linear, quadratic):
    if np.linalg.matrix_rank(quadratic) == len(linear):
        return np.linalg.solve(2 * quadratic, -linear)


def _pick(points, linear, quadratic, maximize):
    values = (points * (linear + points @ quadratic)).sum(axis=1)
    best = values.max() if maximize else values.min()
    ties = abs(values - best) <= 32 * np.finfo(float).eps * np.abs(values).max()
    tied = points[ties]
    for axis in range(points.shape[1]):
        smallest = tied[:, axis].min()
        tied = tied[tied[:, axis] <= smallest + 1e-7]
    return np.array(min(tuple(point) for point in tied))


def search(region, point_at, fitted, linear, quadratic, *, maximize):
    """Search a feasible grid and polish from the grid and design starts with SLSQP."""
    scale = max(np.abs(linear).max(), np.abs(quadratic).max())
    if scale:
        linear, quadratic = linear / scale, quadratic / scale
    width = len(linear)
    density = min(81, int(80_000 ** (1 / width)))
    axes = [np.linspace(lo, hi, density) for lo, hi in zip(region.lower, region.upper, strict=True)]
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, width)
    sign = -1 if maximize else 1

    def leverage(points):
        return region.leverage(point_at(np.atleast_2d(points)))

    def feasible(points):
        return points[region.contains(points, leverage(points))]

    def objective(point):
        return sign * point @ (linear + quadratic @ point)

    def gradient(point):
        return sign * (linear + 2 * quadratic @ point)

    grid = feasible(grid)
    values = sign * (grid * (linear + grid @ quadratic)).sum(axis=1)
    grid_starts = grid[np.argsort(values, kind="stable")[:6]]
    center = (region.lower + region.upper) / 2
    starts = np.vstack([grid_starts, fitted, center])
    stationary = _stationary(linear, quadratic)
    stationary_supported = (
        stationary is not None and region.contains(stationary, leverage(stationary))[0]
    )
    if stationary_supported:
        starts = np.vstack([starts, stationary])
    constraint = {"type": "ineq", "fun": lambda point: region.max_leverage - leverage(point)[0]}
    bounds = list(zip(region.lower, region.upper, strict=True))
    solutions = [
        minimize(
            objective,
            point,
            jac=gradient,
            bounds=bounds,
            constraints=constraint,
            method="SLSQP",
            options={"ftol": 1e-14},
        ).x
        for point in np.unique(starts, axis=0)
    ]
    candidates = feasible(np.vstack([starts, solutions]))
    eigenvalues = np.linalg.eigvalsh(quadratic) * scale
    best = (
        stationary
        if stationary_supported and (sign * eigenvalues > 0).all()
        else _pick(candidates, linear, quadratic, maximize)
    )
    # Normalize solver roundoff at a known point, checking the point itself before labeling it.
    close = 32 * np.finfo(float).eps
    face = np.where(abs(best - region.lower) <= close, region.lower, best)
    face = np.where(abs(face - region.upper) <= close, region.upper, face)
    neighbors = fitted[(abs(fitted - best) <= close).all(axis=1)]
    for candidate in feasible(np.vstack([neighbors, face])):
        if objective(candidate) <= objective(best) + close * max(1, abs(objective(best))):
            best = candidate
            break
    return {
        "coded": best.tolist(),
        "stationary": stationary.tolist() if stationary is not None else None,
        "eigenvalues": eigenvalues.tolist(),
    }
