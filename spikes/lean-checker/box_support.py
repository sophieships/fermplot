"""Decide exactly whether every real row in a box stays within the fitted leverage limit.

Question. X is the stored binary64 model matrix, G = XᵀX, h(x) = xᵀ G⁻¹ x, h_max the largest h over
the rows of X. A box is a list of closed intervals [l_i, u_i] with binary64 endpoints, one per model
column, as equipment_bounds._row() returns. Is h(x) <= h_max (1 + 10⁻⁹) for every real x in it?

Integers. Z = s X is integral for a power of two s. With M = adj(ZᵀZ) and D = det(ZᵀZ) > 0,
h(x) = s² xᵀMx / D and h_max = T / D, where T = max z M zᵀ over the rows z of Z. Let d be a common
denominator of the endpoints, c = d (l + u) and r = d (u - l). The rows of the box are
x = (c + r∘t) / (2d) with t in [-1, 1]ᵖ, so the question is whether
    Q(t) = (c + r∘t)ᵀ M (c + r∘t) <= B,    B = floor(4 d² T (10⁹ + 1) / (10⁹ s²)).
Q is an integer at every sign vector t, so taking the floor loses nothing there.

Vertices. M is positive definite, so M_ii > 0 and Q is convex in each t_i separately. Moving one
coordinate at a time to its better end never lowers Q. The maximum is at a sign vector, where t_i² = 1:
    Q(t) = v + 2 Σ g_i t_i + Σ_{i≠j} P_ij t_i t_j,
    v = cᵀMc + Σ M_ii r_i²,    g_i = r_i (Mc)_i,    P_ij = r_i M_ij r_j.

Three facts decide the box. Write R_i = Σ_{j≠i} |P_ij| over the coordinates still free.
 1. Q <= v + Σ (2 |g_i| + R_i). The linear part is exact, so cancellation inside Mc is kept and
    only the second-order cross terms are bounded by absolute values.
 2. The part of Q containing t_i is 2 t_i (g_i + Σ P_ij t_j). If |g_i| >= R_i, then t_i = sign(g_i)
    is optimal whatever the others are, and t_i can be fixed.
 3. Fixing t_i = e replaces v by v + 2 e g_i and each g_j by g_j + e P_ij. The same form remains.
Branching on t_i = -1 and +1 covers every sign vector. within=True therefore means that each branch
was closed by fact 1. within=False comes with a corner of the box whose exact Q exceeds B. Running
out of nodes gives within=None, which says nothing and must be treated as not proven.

A box of model rows treats columns such as A, A² and AB as independent. For models with those terms
a False corner need not be the row of any setting. Split the box; do not report a violation from it.
"""

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from app.services.exact_design import adjugate, integer_rows

SLACK = Fraction(1, 10**9)
MAX_NODES = 256
_MAX_BITS = 4096  # The size budget of prediction_covariance_error_bound()


@dataclass(frozen=True, slots=True)
class BoxDecision:
    """within is a proof either way, or None. witness is a corner past the limit."""

    within: bool | None
    nodes: int
    witness: tuple[float, ...] | None = None


@dataclass(frozen=True, slots=True, eq=False)
class LeverageLimit:
    """Exact leverage limit of one fitted model matrix. Build once per fit and reuse."""

    inverse: np.ndarray
    determinant: int
    scale: int
    top: int

    @classmethod
    def from_rows(cls, x: np.ndarray) -> "LeverageLimit | None":
        """Return None for an empty, nonfinite, oversized or rank-deficient matrix."""
        if x.ndim != 2 or x.dtype != np.float64 or not 0 < x.size <= 200_000:
            return None
        if x.shape[1] > 32 or not np.isfinite(x).all():
            return None
        rows, scale = integer_rows(x)
        if x.shape[1] * int(max(abs(rows).flat)).bit_length() > _MAX_BITS:
            return None
        solved = adjugate(rows.T @ rows)
        if solved is None:
            return None
        inverse, determinant = solved
        distinct = np.array(sorted(set(map(tuple, rows.tolist()))), dtype=object)
        top = max(((distinct @ inverse) * distinct).sum(axis=1))
        return cls(inverse, determinant, scale, top)

    @property
    def maximum(self) -> Fraction:
        """The exact largest leverage of a fitted row."""
        return Fraction(self.top, self.determinant)

    def screen(self, covariance_error: Fraction) -> float:
        """Largest binary64 t such that a stored-factor leverage of at most t proves support.

        prediction_covariance_error_bound() gives e with stored >= (1 - e) h for every row, so
        stored <= (1 - e) h_max (1 + 10⁻⁹) implies h <= h_max (1 + 10⁻⁹).
        """
        if not 0 <= covariance_error < 1:
            raise ValueError("The covariance error must be in [0, 1)")
        exact = (1 - covariance_error) * self.maximum * (1 + SLACK)
        value = float(exact)
        return value if Fraction(value) <= exact else math.nextafter(value, -math.inf)

    def decide(self, row: np.ndarray, *, max_nodes: int = MAX_NODES) -> BoxDecision:
        """Decide h(x) <= h_max (1 + 10⁻⁹) for every real x with row[i, 0] <= x_i <= row[i, 1]."""
        p = len(self.inverse)
        if row.shape != (p, 2) or row.dtype != np.float64 or not np.isfinite(row).all():
            raise ValueError("A box needs one finite binary64 interval per model column")
        if (row[:, 0] > row[:, 1]).any():
            raise ValueError("A box needs ordered endpoints")
        ends, d = integer_rows(row)
        center, radius = ends[:, 0] + ends[:, 1], ends[:, 1] - ends[:, 0]
        unit = SLACK.denominator
        budget = 4 * d * d * self.top * (unit + 1) // (unit * self.scale**2)

        free = [i for i in range(p) if radius[i]]
        r = radius[free]
        lead = self.inverse @ center
        pair = (self.inverse[np.ix_(free, free)] * r * r[:, None]).tolist()
        value = center @ lead + sum(pair[i][i] for i in range(len(free)))
        for i in range(len(free)):
            pair[i][i] = 0
        gain = (lead[free] * r).tolist()
        reach = [sum(map(abs, line)) for line in pair]

        stack = [_Node(value, gain, reach, set(range(len(free))), {})]
        nodes = 0
        while stack:
            if nodes >= max_nodes:
                return BoxDecision(None, nodes)
            nodes += 1
            node = stack.pop()
            if node.upper() <= budget:
                continue
            node.settle(pair)
            if node.upper() <= budget:
                continue
            corner = node.copy()
            while corner.live:
                corner.fix(max(corner.live, key=lambda i: abs(corner.gain[i])), pair)
            if corner.value > budget:
                chosen = row[:, 0].copy()
                for i, sign in corner.signs.items():
                    chosen[free[i]] = row[free[i], int(sign > 0)]
                return BoxDecision(False, nodes, tuple(chosen.tolist()))
            # With no free coordinate upper() == value, so one of the tests above has returned.
            axis = max(node.live, key=lambda i: node.reach[i] - abs(node.gain[i]))
            for sign in (-1, 1):
                child = node.copy()
                child.fix(axis, pair, sign)
                stack.append(child)
        return BoxDecision(True, nodes)


@dataclass(slots=True)
class _Node:
    """Q with some signs fixed: v, g and R of the module derivation, and the free coordinates."""

    value: int
    gain: list[int]
    reach: list[int]
    live: set[int]
    signs: dict[int, int]

    def copy(self) -> "_Node":
        return _Node(self.value, self.gain[:], self.reach[:], set(self.live), dict(self.signs))

    def upper(self) -> int:
        return self.value + sum(2 * abs(self.gain[i]) + self.reach[i] for i in self.live)

    def fix(self, i: int, pair: list[list[int]], sign: int = 0) -> None:
        """Fix t_i, by default to the sign of its current slope."""
        sign = sign or (1 if self.gain[i] >= 0 else -1)
        self.live.remove(i)
        self.signs[i] = sign
        self.value += 2 * sign * self.gain[i]
        for j in self.live:
            self.gain[j] += sign * pair[i][j]
            self.reach[j] -= abs(pair[i][j])

    def settle(self, pair: list[list[int]]) -> None:
        """Fix every coordinate whose optimal sign does not depend on the others."""
        while ready := [i for i in self.live if abs(self.gain[i]) >= self.reach[i]]:
            self.fix(ready[0], pair)
