"""Exact and grid-refined extrema of a quadratic over a fitted design hull."""

from itertools import combinations

import numpy as np
from scipy.linalg import eigh, null_space
from scipy.optimize import minimize

from .hull import TOLERANCE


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


def _pick(region, points, linear, quadratic, maximize):
    points = points[region.contains(points)]
    values = (points * (linear + points @ quadratic)).sum(axis=1)
    best = values.max() if maximize else values.min()
    ties = abs(values - best) <= 32 * np.finfo(float).eps * max(1, abs(best))
    tied = points[ties]
    for axis in range(points.shape[1]):
        smallest = tied[:, axis].min()
        tied = tied[tied[:, axis] <= smallest + 1e-7]
    return np.array(min(tuple(point) for point in tied))


def exact(region, linear, quadratic, *, maximize):
    """Enumerate stationary points on the hull interior and every simplex face."""
    if len(linear) > 5:
        return {"refusal": "optimum_too_many_factors"}
    candidates = list(region.points)
    interior = (
        _stationary(
            region.basis.T @ (linear + 2 * quadratic @ region.origin),
            region.basis.T @ quadratic @ region.basis,
        )
        if region.basis.size
        else None
    )
    if interior is not None:
        point = region.origin + region.basis @ interior
        if region.contains(point)[0]:
            candidates.append(point)
    faces = {
        tuple(face)
        for simplex in region.simplices
        for size in range(2, len(simplex) + 1)
        for face in combinations(sorted(simplex), size)
    }
    for face in sorted(faces):
        base, *rest = region.points[list(face)]
        edges = (np.array(rest) - base).T
        weights = _stationary(
            edges.T @ (linear + 2 * quadratic @ base), edges.T @ quadratic @ edges
        )
        if weights is not None and weights.min() >= -TOLERANCE and weights.sum() <= 1 + TOLERANCE:
            candidates.append(base + edges @ weights)
    return {
        "coded": _pick(region, np.array(candidates), linear, quadratic, maximize).tolist(),
        "stationary": None
        if (stationary := _stationary(linear, quadratic)) is None
        else stationary.tolist(),
        "eigenvalues": np.linalg.eigvalsh(quadratic).tolist(),
    }


def _polish(point, normals, offsets, linear, quadratic):
    active = abs(normals @ point - offsets) <= TOLERANCE
    face = normals[active]
    base = point + np.linalg.lstsq(face, offsets[active] - face @ point, rcond=None)[0]
    tangent = null_space(face)
    if tangent.size:
        step = _stationary(
            tangent.T @ (linear + 2 * quadratic @ base), tangent.T @ quadratic @ tangent
        )
        if step is not None:
            candidate = base + tangent @ step
            if (normals @ candidate <= offsets + TOLERANCE).all():
                return candidate
    return base


def refined(region, linear, quadratic, *, maximize):
    """Filter a dense coded grid by the hull, then refine with constrained optimization."""
    if len(linear) > 5:
        return {"refusal": "optimum_too_many_factors"}
    projected = region.coordinates
    rank = projected.shape[1]
    candidates = region.points
    if rank:
        density = min(81, int(80_000 ** (1 / rank)))
        axes = [
            np.linspace(lo, hi, density)
            for lo, hi in zip(projected.min(0), projected.max(0), strict=True)
        ]
        grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape((-1, rank))
        grid = grid[(grid @ region.normals.T <= region.offsets + TOLERANCE).all(axis=1)]
        b = region.basis.T @ (linear + 2 * quadratic @ region.origin)
        matrix = region.basis.T @ quadratic @ region.basis
        sign = -1 if maximize else 1

        def objective(x):
            return sign * x @ (b + matrix @ x)

        def gradient(x):
            return sign * (b + 2 * matrix @ x)

        values = sign * (grid * (b + grid @ matrix)).sum(axis=1)
        starts = np.vstack([grid[np.argsort(values, kind="stable")[:6]], projected])
        constraint = {
            "type": "ineq",
            "fun": lambda x: region.offsets - region.normals @ x,
            "jac": lambda x: -region.normals,
        }
        solutions = [
            minimize(
                objective,
                x,
                jac=gradient,
                constraints=constraint,
                method="SLSQP",
                options={"ftol": 1e-14},
            )
            for x in starts
        ]
        local = [
            _polish(fit.x, region.normals, region.offsets, b, matrix)
            for fit in solutions
            if fit.success
        ]
        candidates = np.vstack([candidates, region.origin + np.array(local) @ region.basis.T])
    eigenvalues, vectors = eigh(quadratic)
    stationary = None
    if np.linalg.matrix_rank(quadratic) == len(linear):
        stationary = (-0.5 * vectors @ ((vectors.T @ linear) / eigenvalues)).tolist()
    return {
        "coded": _pick(region, candidates, linear, quadratic, maximize).tolist(),
        "stationary": stationary,
        "eigenvalues": eigenvalues.tolist(),
    }
