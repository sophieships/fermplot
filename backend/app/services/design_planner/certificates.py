"""Exact sensitivity bounds against fractional allocations on a common finite pool."""

import math
from fractions import Fraction

import numpy as np

from app.schemas.design_planner import PlannerEfficiency
from app.services.exact_design import adjugate, integer_rows


def _down(numerator: int, denominator: int) -> float:
    exact = Fraction(numerator, denominator)
    rounded = float(exact)
    return math.nextafter(rounded, 0.0) if rounded > exact else rounded


def efficiency(
    design: np.ndarray,
    pool: np.ndarray,
    predictions: np.ndarray,
    target: int,
    existing: int,
    centers: int,
    model: str,
) -> PlannerEfficiency | None:
    """Bound D, I and target efficiency holding prior rows and reserved centers fixed.

    The common pool includes every nonreserved row of every proposal. The
    guarantees start at the binary64 model rows, after coding the decimal values.
    """
    n, p = design.shape
    if p**2 * (n + len(pool) + len(predictions)) > 1_000_000:
        return None
    # A common power of two cancels from each sensitivity ratio.
    rows, _ = integer_rows(np.vstack((design, pool)))
    if p * max(abs(rows).flat).bit_length() > 2048:
        return None
    k = n - existing - centers
    fixed = np.vstack((rows[:existing], rows[n - centers : n]))
    candidates = rows[n:]
    prior = fixed.T @ fixed
    inverse = adjugate(rows[:n].T @ rows[:n])
    if inverse is None:
        return None
    adj, determinant = inverse
    factor = math.gcd(determinant, *adj.flat)
    adj, determinant = adj // factor, determinant // factor

    def limit(gradient: np.ndarray) -> int:
        peak = ((candidates @ gradient) * candidates).sum(axis=1).max()
        return (gradient * prior).sum() + k * peak

    grid, _ = integer_rows(predictions)
    moment = grid.T @ grid
    vector = adj[:, target]
    return PlannerEfficiency(
        pool="quadratic_grid" if model == "full_quadratic" else "corners",
        pool_size=len(pool),
        fixed_count=existing + centers,
        added_count=k,
        d_efficiency_lower_bound=_down(p * determinant, limit(adj)),
        i_efficiency_lower_bound=_down(
            (adj * moment).sum() * determinant, limit(adj @ moment @ adj)
        ),
        c_efficiency_lower_bound=_down(
            vector[target] * determinant, limit(np.outer(vector, vector))
        ),
    )
