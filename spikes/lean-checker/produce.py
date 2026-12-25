"""Untrusted proposals for the three-factor box checker."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from fractions import Fraction as Q
from itertools import pairwise, product
from math import lcm

from sos import support_sos

Box = Sequence[tuple[Q, Q]]
Vector = tuple[Q, ...]
_GRID = tuple(product(range(5), repeat=3))


def _features(a: Q, b: Q, c: Q) -> Vector:
    return (Q(1), a, b, c, a * b, a * c, b * c, a * a, b * b, c * c)


def _dot(x: Iterable[Q], y: Iterable[Q]) -> Q:
    return sum((a * b for a, b in zip(x, y, strict=True)), Q(0))


def _scale(values: Sequence[Q]) -> tuple[int, list[int]]:
    d = lcm(*(x.denominator for x in values))
    return d, [x.numerator * (d // x.denominator) for x in values]


def _inverse(columns: list[Vector]) -> list[list[Q]]:
    matrix = [
        [_dot(x, y) for y in columns] + [Q(i == j) for j in range(len(columns))]
        for i, x in enumerate(columns)
    ]
    # A nonsingular Gram matrix is positive definite, so no pivot can vanish.
    for i, row in enumerate(matrix):
        if not row[i]:
            raise ValueError("rank-deficient quadratic design")
        pivot = matrix[i] = [x / row[i] for x in row]
        for j, other in enumerate(matrix):
            if j != i and (k := other[i]):
                matrix[j] = [x - k * y for x, y in zip(other, pivot, strict=True)]
    return [row[len(columns) :] for row in matrix]


def _lines(axis: int) -> Iterator[slice]:
    stride = (25, 5, 1)[axis]
    for i, index in enumerate(_GRID):
        if index[axis] == 0:
            yield slice(i, i + 5 * stride, stride)


def _controls(values: Vector) -> list[int]:
    _, net = _scale(values)
    for axis in range(3):
        for line in _lines(axis):
            a, b, c, d, e = net[line]
            net[line] = (
                36 * a,
                -39 * a + 144 * b - 108 * c + 48 * d - 9 * e,
                26 * a - 128 * b + 240 * c - 128 * d + 26 * e,
                -9 * a + 48 * b - 108 * c + 144 * d - 39 * e,
                36 * e,
            )
    return net


def _split(net: list[int], axis: int, t: Q) -> tuple[list[int], list[int]]:
    left, right = net.copy(), net.copy()
    p, q = t.numerator, t.denominator
    for line in _lines(axis):
        row = net[line]
        lo, hi = [], []
        # A common q^4 preserves signs in both children at any rational cut.
        for power in range(4, -1, -1):
            lo.append(row[0] * q**power)
            hi.append(row[-1] * q**power)
            row = [(q-p)*a + p*b for a, b in pairwise(row)]
        left[line], right[line] = lo, hi[::-1]
    return left, right


def _position(box: Box, index: tuple[int, ...]) -> Vector:
    return tuple(lo + (hi - lo) * i / 4 for (lo, hi), i in zip(box, index, strict=True))


def _tokens(values: Iterable[object]) -> str:
    return " ".join(map(str, values))


def _exhibit(
    box: Box, sample: Callable[[Vector], Vector], maxima: Sequence[Vector],
    inverse: list[list[Q]], bound: Q, budget: int,
) -> str:
    values = [sample(_position(box, index)) for index in _GRID]
    root = tuple(map(_controls, zip(*values, strict=True)))
    witness = None
    pending = [(box, root)]
    plan = []
    while pending:
        cell, nets = pending.pop()
        support, margin, low, high = nets
        gap = low if witness else high
        if min(support) < 0 < min(margin) and min(gap) > 0:
            proof = next((s for row in maxima if (s := support_sos(inverse, bound, cell, row))), None)
            if proof:
                plan.append(f"sos {proof} 0 0")
                continue
        for net, strict in ((support, False), (margin, True), (gap, True)):
            worst = min(net)
            if worst < 0 or (strict and worst == 0):
                index = _GRID[net.index(worst)]
                break
        else:
            plan.append("leaf")
            continue

        # Interior controls need not be attained. Check the suggested point directly.
        point = _position(cell, index)
        s, m, g0, g1 = sample(point)
        if s < 0 or m <= 0 or g0 <= 0:
            return "point " + _tokens(point)
        if witness is None and g1 <= 0:
            witness, pending = point, [(box, root)]
            plan.clear()
            continue
        if budget <= 0:
            return "cover leaf"
        budget -= 1
        # Midpoints alone may never put a zero of H-h on a face.
        anchor = next(((i,x) for row in maxima
                       if net is support and all(a <= v <= b for (a,b),v in zip(cell,row,strict=True))
                       for i,x in enumerate(row) if cell[i][0] < x < cell[i][1]), None)
        if anchor is not None:
            axis, cut = anchor
        else:
            axis = max(
                (i for i,j in enumerate(index) if 0 < j < 4),
                key=lambda i: (min(map(min, _split(net, i, Q(1,2)))), cell[i][1] - cell[i][0]),
            )
            cut = sum(cell[axis])/2
        lo, hi = cell[axis]
        fraction = (cut - lo)/(hi - lo)
        plan.append(f"split {'ABC'[axis]} {cut}")
        left, right = zip(*(_split(field, axis, fraction) for field in nets), strict=True)
        for interval, child in (((cut, hi), right), ((lo, cut), left)):
            bounds = list(cell)
            bounds[axis] = interval
            pending.append((bounds, child))
    prefix = ("straddle", *witness) if witness else ("cover",)
    return _tokens((*prefix, *plan))


def propose(
    rows: Sequence[tuple[Q, Q, Q, Q]],
    box: Box,
    side: str,
    limit: Q,
    t: tuple[Q, Q],
    budget: int = 128,
) -> str:
    """Return the model and exhibit tokens, spending at most budget splits."""
    if len(rows) <= 10:
        raise ValueError("the quadratic fit needs positive residual degrees of freedom")
    design = [_features(a, b, c) for a, b, c, _ in rows]
    columns = list(zip(*design, strict=True))
    y = [row[3] for row in rows]
    inverse = _inverse(columns)
    d, scaled = _scale([v for row in inverse for v in row])
    rhs = [_dot(column, y) for column in columns]
    beta = [_dot(row, rhs) for row in inverse]
    rss = sum(((_dot(x, beta) - v) ** 2 for x, v in zip(design, y, strict=True)), Q(0))
    variance = rss / (len(rows) - 10)

    def leverage(x: Vector) -> Q:
        return _dot(x, (_dot(row, x) for row in inverse))

    scores = list(map(leverage, design))
    bound = max(scores)
    maxima = [row[:3] for row,h in zip(rows, scores, strict=True) if h == bound]
    model = _tokens((d, *scaled, *beta, variance, bound))
    direction = {"upper": 1, "lower": -1}[side]

    def sample(point: Vector) -> Vector:
        x = _features(*point)
        h = leverage(x)
        margin = direction * (limit - _dot(x, beta))
        width = variance * (1 + h)
        return bound - h, margin, *(margin**2 - u**2 * width for u in t)

    return model + "\n" + _exhibit(box, sample, maxima, inverse, bound, budget)
