"""Untrusted exact sums of squares for the leverage gap H - h on a closed box.

With u = x - anchor the producer looks for nonnegative weights with

    H - h(x) = sum w (c . features(x))^2 + sum w (x_A - lo)(hi - x_A)(c . (1, x))^2.

The box terms have weight on single coordinates u_j^2, which turns their -u_A^2 u_j^2 into a positive
quartic diagonal and costs (anchor_A - lo)(hi - anchor_A) u_j^2 of the curvature at the anchor. An
exact LDL' of the remaining 10 by 10 Gram matrix gives the free squares. None means that no weight
on the short list below worked. It says nothing about the sign of H - h.
"""

from collections.abc import Sequence
from fractions import Fraction as Q
from math import ceil, gcd, isqrt, lcm

Matrix = list[list[Q]]

# Same order as _features in produce.py: 1, x, y, z, xy, xz, yz, xx, yy, zz.
_PAIRS = ((0, 1), (0, 2), (1, 2), (0, 0), (1, 1), (2, 2))
_SLOT = {p: 4 + k for k, (i, j) in enumerate(_PAIRS) for p in ((i, j), (j, i))}
_LEVELS = tuple(Q(n, 8) for n in (4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 20, 24, 32, 40, 48, 64, 96, 128))


def _shift(p: Sequence[Q]) -> Matrix:
    """Rows expand features(u + p) in features(u)."""
    rows = [[Q(i == j) for j in range(10)] for i in range(10)]
    for i in range(3):
        rows[1 + i][0] = p[i]
    for k, (i, j) in enumerate(_PAIRS, 4):
        rows[k][0] = p[i] * p[j]
        rows[k][1 + i] += p[j]
        rows[k][1 + j] += p[i]
    return rows


def _times(a: Matrix, b: Matrix) -> Matrix:
    columns = list(zip(*b, strict=True))
    return [[sum((x * y for x, y in zip(r, c, strict=True) if x and y), Q(0)) for c in columns] for r in a]


def _gram(inverse: Sequence[Sequence[Q]], H: Q, anchor: Sequence[Q]) -> Matrix:
    """A symmetric Gram matrix of H - h in features(u), with the terms u_i u_j on the linear block."""
    s = _shift(anchor)
    c = _times(list(map(list, zip(*s, strict=True))), _times([list(r) for r in inverse], s))
    g = [[-(c[i][j] + c[j][i]) / 2 for j in range(10)] for i in range(10)]
    g[0][0] += H
    for k, (i, j) in enumerate(_PAIRS, 4):
        g[1 + i][1 + j] += g[0][k]
        g[1 + j][1 + i] += g[0][k]
        g[0][k] = g[k][0] = Q(0)
    return g


def _squares(g: Matrix) -> list[tuple[Q, list[Q]]] | None:
    """Exact LDL' as (pivot, row) pairs, or None if g is not positive semidefinite."""
    g = [row[:] for row in g]
    out = []
    for i, row in enumerate(g):
        pivot = row[i]
        if pivot < 0 or (pivot == 0 and any(row)):
            return None
        if pivot:
            unit = [v / pivot for v in row]
            out.append((pivot, unit))
            for r in range(i + 1, len(g)):
                if f := g[r][i]:
                    g[r] = [a - f * b for a, b in zip(g[r], unit, strict=True)]
    return out


def _term(kind: str, weight: Q, row: Sequence[Q]) -> str:
    """Move the content of the row into the weight, so that the coefficients are coprime integers."""
    d = lcm(*(v.denominator for v in row))
    ints = [int(v * d) for v in row]
    content = gcd(*ints)
    return " ".join(map(str, (kind, weight * Q(content, d) ** 2, *(v // content for v in ints))))


def _box_square(g: Matrix, room: tuple[Q, Q], a: int, j: int, w: Q) -> None:
    """Subtract w (left + u_a)(right - u_a) v^2 from g, where v = u_j, or 1 if j is -1."""
    left, right = room
    k = 1 + a if j < 0 else _SLOT[a, j]
    g[1 + j][1 + j] -= w * left * right
    g[1 + j][k] -= w * (right - left) / 2
    g[k][1 + j] -= w * (right - left) / 2
    g[k][k] += w


def _scale(x: Q) -> Q:
    # This approximation chooses trial weights. The decomposition itself is exact.
    shift = (x.numerator.bit_length() - x.denominator.bit_length()) // 2 - 16
    step = Q(2) ** shift
    return isqrt(x // (step * step)) * step


def support_sos(
    inverse: Sequence[Sequence[Q]], H: Q, box: Sequence[tuple[Q, Q]], anchor: Sequence[Q]
) -> str | None:
    """Return the count and terms of a decomposition of H - h, or None if the search finds none."""
    if any(not lo <= p <= hi for (lo, hi), p in zip(box, anchor, strict=True)):
        return None
    base = _gram(inverse, H, anchor)
    room = [(p - lo, hi - p) for (lo, hi), p in zip(box, anchor, strict=True)]
    live = [a for a in range(3) if any(room[a])]
    for k, axes in enumerate([(), (0,), (1,), (2,), *_PAIRS]):
        if not set(axes) <= set(live):  # u_a is 0 on a collapsed axis, so these features vanish.
            for r in range(10):
                base[k][r] = base[r][k] = Q(0)

    fixed = {}
    for a in live:  # On a face the gap may have a slope into the box.
        left, right = room[a]
        slope = 2 * base[0][1 + a]
        if left * right == 0 and slope * (right - left) > 0:
            fixed[a, -1] = slope / (right - left)
            _box_square(base, room[a], a, -1, fixed[a, -1])
    if any(base[1 + a][1 + a] <= 0 for a in live):
        return None

    # Relative loss of curvature per unit of weight on u_a^2 u_j^2, by its cheaper multiplier.
    choice = {}
    for k, (i, j) in enumerate(_PAIRS, 4):
        if i in live and j in live:
            choice[k] = min(
                (max(room[a][0] * room[a][1], sum(room[a]) ** 2 / 64) / base[1 + b][1 + b], a, b)
                for a, b in ((i, j), (j, i))
            )
    # Least total loss for a quartic block of rank one, and enough for any block at level 1.
    scale = {k: _scale(c) for k, (c, _, _) in choice.items()}
    need = {k: sum(abs(base[k][r]) * scale[r] for r in choice) / scale[k] for k in choice}
    back = _shift([-p for p in anchor])
    for level in _LEVELS:
        g = [row[:] for row in base]
        weights = dict(fixed)
        for k, (_, a, j) in choice.items():
            value = level * need[k]
            step = Q(2) ** (value.numerator.bit_length() - value.denominator.bit_length() - 12)
            weights[a, j] = ceil(value / step) * step
            _box_square(g, room[a], a, j, weights[a, j])
        if (free := _squares(g)) is None:
            continue
        terms = [_term("free", w, _times([row], back)[0]) for w, row in free]
        for (a, j), w in weights.items():
            row = [Q(1), *[Q(0)] * 3] if j < 0 else [-anchor[j], *(Q(i == j) for i in range(3))]
            terms.append(_term(f"axis {'ABC'[a]}", w, row))
        return " ".join((str(len(terms)), *terms))
    return None
