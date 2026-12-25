"""Check box_support against an independent reference and the shipped tolerance test.

python box_support_checks.py [section ...]
All sections run by default.

Reference. h(x) = det(G + xᵀx) / det(G) - 1, by rational elimination on a freshly built G, at all
2ᵏ corners of the box. h is convex, so the largest corner is the maximum over the box. The reference uses determinants.
"""

import math
import random
import sys
import time
import traceback
from collections import Counter
from fractions import Fraction as F
from itertools import product

import numpy as np
from app.services.effects.fit.equipment_bounds import PredictionSurface, _product, _projections, _row
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound

import support_sign as sign
from box_support import LeverageLimit

from support_repro import fit as fit_numbers
from support_repro import standard

LIMIT = 1 + F(1, 10**9)
PASSES = PredictionSurface.passes


# Reference
def det(matrix):
    a, value = [list(map(F, r)) for r in matrix], F(1)
    for i in range(len(a)):
        k = next((r for r in range(i, len(a)) if a[r][i]), None)
        if k is None:
            return F(0)
        if k != i:
            a[i], a[k], value = a[k], a[i], -value
        value *= a[i][i]
        for r in range(i + 1, len(a)):
            m = a[r][i] / a[i][i]
            if m:
                a[r] = [v - m * w for v, w in zip(a[r], a[i])]
    return value


def gram(rows):
    rows = [[F(v) for v in r] for r in rows]
    p = range(len(rows[0]))
    return [[sum(r[i] * r[j] for r in rows) for j in p] for i in p]


class Reference:
    def __init__(self, x):
        self.gram = gram(x.tolist())
        self.det = det(self.gram)
        self.top = max(map(self.leverage, sorted(set(map(tuple, x.tolist())))))

    def leverage(self, row):
        row = [F(v) for v in row]
        return det([[g + a * b for g, b in zip(line, row)]
                    for line, a in zip(self.gram, row)]) / self.det - 1

    def worst(self, box):
        """Exact maximum of h over the box, relative to the limit, minus 1."""
        corners = product(*(sorted(set(ends)) for ends in box.tolist()))
        return max(map(self.leverage, corners)) / (self.top * LIMIT) - 1


def agree(limit, reference, box, truth=None, **options):
    """Compare one decision, and replay its witness, against the reference."""
    truth = reference.worst(box) if truth is None else truth
    got = limit.decide(box, **options)
    if got.within is None:
        return got, truth
    assert got.within == (truth <= 0), (box.tolist(), got, float(truth))
    if not got.within:
        assert all(v in ends for v, ends in zip(got.witness, box.tolist()))
        assert reference.leverage(got.witness) > reference.top * LIMIT
    return got, truth


def intervals(center, radius):
    center, radius = np.array(center, float), np.array(radius, float)
    return np.column_stack((center - radius, center + radius))


# Weaker methods, in exact arithmetic, to show what the exact decision adds
def weaker(limit, box):
    m = [[F(int(v)) * limit.scale**2 / limit.determinant for v in r] for r in limit.inverse.tolist()]
    top, p = limit.maximum * LIMIT, range(len(m))
    low, high = ([F(v) for v in column] for column in box.T.tolist())
    c, r = [(a + b) / 2 for a, b in zip(low, high)], [(b - a) / 2 for a, b in zip(low, high)]
    raw = sum(max(m[i][j] * a * b for a in (low[i], high[i]) for b in (low[j], high[j]))
              for i in p for j in p)
    lead = [sum(m[i][j] * c[j] for j in p) for i in p]
    centered = sum(c[i] * lead[i] + 2 * abs(lead[i]) * r[i] for i in p)
    centered += sum(abs(m[i][j]) * r[i] * r[j] for i in p for j in p)
    return {"raw interval form": raw <= top, "centered bound": centered <= top}


# Random designs. "collinear" columns nearly cancel, as in support_sign.pattern().
def designs(count, sizes=(2, 3, 4), label="box"):
    rng = random.Random(label)
    while count:
        p, collinear = rng.choice(sizes), rng.random() < 0.5
        x = np.array([[1.0] + [float(rng.randint(-8, 8)) for _ in range(p - 1)]
                      for _ in range(p + rng.randint(1, 4))])
        if collinear and p > 2:
            x[:, 2] += x[:, 1] * 2.0 ** rng.randint(6, 24)
        limit = LeverageLimit.from_rows(x)
        if limit is None:
            assert det(gram(x.tolist())) == 0
            continue
        count -= 1
        yield rng, x, limit, collinear and p > 2


def direction(rng, x):
    """Radii in the scale of each column, some of them zero."""
    span = abs(x).max(axis=0)
    radius = [0.0] + [s * rng.choice((0, 1, 1, 2.0**-6)) * rng.random() for s in span[1:]]
    return np.array(radius if any(radius) else [0.0, *span[1:]])


def check_vertices():
    """Random boxes at many widths, including nearly collinear columns."""
    seen = Counter()
    for rng, x, limit, collinear in designs(120):
        reference = Reference(x)
        assert limit.maximum == reference.top
        center = x[rng.randrange(len(x))] * rng.choice((0.0, 0.5, 0.875, 1.0))
        center[0] = 1.0
        radius = direction(rng, x)
        for power in (0, -2, -5, -10, -20, -40):
            box = intervals(center, radius * 2.0**power)
            got, truth = agree(limit, reference, box)
            kind = "collinear" if collinear else "ordinary"
            seen[kind, got.within] += 1
    print("  decisions, all equal to the reference:", dict(seen))
    assert len(seen) == 4 and None not in {w for _, w in seen}


def last(proved, high=1.0):
    """Largest box scale proved, to the last bit."""
    low = 0.0
    while proved(high):
        high *= 2
    while low < (mid := (low + high) / 2) < high:
        low, high = (mid, high) if proved(mid) else (low, mid)
    return low, high


def check_edge():
    """The decision flips at the same adjacent binary64 scale as the reference."""
    gaps, short = [], {"raw interval form": [], "centered bound": []}
    for rng, x, limit, _ in designs(40, label="edge"):
        reference, center, radius = Reference(x), x.mean(axis=0), direction(rng, x)

        def scaled(s):
            return intervals(center, radius * s)

        low, high = last(lambda s: reference.worst(scaled(s)) <= 0)
        a, below = agree(limit, reference, scaled(low))
        b, above = agree(limit, reference, scaled(high))
        assert a.within is True and b.within is False
        gaps.append(float(above - below))
        for name, scales in short.items():
            scales.append(last(lambda s: weaker(limit, scaled(s))[name])[0] / low)
    print(f"  {len(gaps)} flips at the same adjacent scale; relative h step {min(gaps):.0e} to {max(gaps):.0e}")
    for name, scales in short.items():
        print(f"  {name}: largest width proved is {min(scales):.1e} to {max(scales):.3f} of the exact one,"
              f" median {sorted(scales)[20]:.3f}")


def check_hard():
    """Wide boxes whose maximum is within 2·10⁻⁶ of the limit."""
    seen, most = Counter(), 0
    for rng, x, limit, _ in designs(240, sizes=(3, 4, 5, 6), label="hard"):
        reference, span = Reference(x), abs(x).max(axis=0)
        radius = np.array([rng.uniform(0.2, 1) * s for s in span])
        slope = rng.choice((0.02, 0.1, 0.3))
        center = np.array([rng.uniform(-slope, slope) * s for s in span])
        size = math.sqrt(reference.worst(intervals(center, radius)) + 1)
        for factor in (1 - 1e-6, 1 + 1e-6):
            box = intervals(center * factor / size, radius * factor / size)
            got, truth = agree(limit, reference, box)
            short, _ = agree(limit, reference, box, truth, max_nodes=1)
            most = max(most, got.nodes)
            seen["one node", short.within] += 1
            seen["full", got.within] += 1
    print(f"  {dict(seen)}; at most {most} nodes")
    assert seen["one node", None] and seen["full", True] == seen["full", False] == 240


# Shipped predictor on the support_sign reproducers
BOXES = {  # pattern, distinct runs, copies, k, A, B, B half widths
    "128 runs": (1, 8, 16, 20, "0.5", "524290.287955870810267322", ("1e-10", "1e-9")),
    "4096 runs": (1, 8, 512, 22, "3", "12582910.866281418194734352", ("1e-10", "1e-9", "1e-8")),
    "gated, 8 runs": (21, 8, 1, 23, "3", "25165822.080645148524673611", ("1e-18",)),
}


def check_ordinary():
    """Standard designs: shipped and exact tests on the same row boxes, with cost."""
    rng = random.Random("ordinary")
    print("  design: p | shipped pass, exact pass, exact only, undecided of 240 | nodes | ms per box (shipped)")
    for name, (points, model) in standard().items():
        p = fit_numbers(points, model, True).predictor
        limit = LeverageLimit.from_rows(p.fit.x)
        surface, reference = PredictionSurface(p, None), Reference(p.fit.x)
        columns, seen, most, spent, base = p.fit.x.shape[1], Counter(), 0, 0.0, 0.0
        assert limit.maximum == reference.top
        for trial in range(240):
            width = 2.0 ** -rng.randint(0, 9)
            box = []
            for lo, hi in p.region.bounds:
                u = rng.uniform(lo, hi) if trial % 3 else 0.0
                box.append((max(lo, u - width), min(hi, u + width)))
            row = _row(p, None, tuple(box))
            t0 = time.perf_counter()
            got = limit.decide(row)
            t1 = time.perf_counter()
            shipped = surface.passes(None, tuple(box))
            spent, base = spent + t1 - t0, base + time.perf_counter() - t1
            most = max(most, got.nodes)
            seen[shipped, got.within] += 1
            assert not (shipped and got.within is False)
            point = np.array([1.0, *(math.prod(sum(box[f]) / 2 for f in t) for t in p.design.terms)])
            label = p.region.support(tuple(point[1 : 1 + len(box)]), p.fit.prediction_leverage(point))["status"]
            exact = limit.decide(np.column_stack((point, point))).within
            assert exact == (label in sign.SUPPORTED)
            seen["center", exact] += 1
            corners = 2 ** int((row[:, 0] < row[:, 1]).sum())
            if corners <= 32 and trial < 60 or corners <= 512 and trial < 2:
                agree(limit, reference, row)
                seen["reference"] += 1
        both, gained = seen[True, True], seen[False, True]
        assert not seen[True, None]
        print(f"  {name}: {columns} | {both}, {both + gained}, {gained}, {240 - both - gained - seen[False, False]} |"
              f" {most} | {spent / .24:.2f} ({base / .24:.2f}); {seen["reference"]} compared with the reference;"
              f" {seen["center", True]} of 240 centers supported")


def wire(p, limit):
    assert not p.design.blocked
    region, seen = p.region, Counter()
    cut, shipped = limit.screen(prediction_covariance_error_bound(p.fit)), region.support
    region.leverage_limit = math.inf

    def support(point, leverage, *, block=None):
        row = p.design.row(dict(enumerate(point)))
        result = shipped(point, leverage, block=block)
        if limit.decide(np.column_stack((row, row))).within is not True and result["status"] != "outside_range":
            result = {**result, "status": "hidden_extrapolation"}
        return result

    def passes(self, block, box):
        row = _row(self.predictor, block, box)
        low, high = _projections(row, p.fit.r_inv.T)
        quick = float(np.square(np.maximum(abs(low), abs(high))).sum()) * (1 + 1e-12) <= cut
        seen["screened" if quick else "exact"] += 1
        return (quick or limit.decide(row).within is True) and PASSES(self, block, box)

    region.support = support
    return passes, seen


def check_cases():
    """Shipped labels, exact decisions, and check_equipment_setting() with the proposed wiring."""
    for name, (i, n, copies, k, a, b, widths) in BOXES.items():
        p = sign.fit(sign.natural(sign.pattern(i, n, copies), k)).predictor
        assert prediction_covariance_error_bound(p.fit) is not None
        limit = LeverageLimit.from_rows(p.fit.x)
        oracle, surface = sign.Oracle(p.fit.x.tolist()), PredictionSurface(p, None)
        assert limit.maximum == oracle.top
        row = np.array([1.0, *sign.coded(a, b, k)])
        point = limit.decide(np.column_stack((row, row)))
        assert sign.by_text(p, a, b).status == "untested" and point.within is False
        print(f"  {name}: center labeled untested, exact decision past limit")

        def model_box(center, width):
            low, high = (sign.coded(a, sign.text(center + s * F(width), 30), k) for s in (-1, 1))
            return tuple(zip(low, high))

        def states(center, width):
            center, width = sign.text(F(center), 18), sign.text(F(width), 18)
            return [r["status"] for r in sign.equipment(p, a, center, "0", width)]

        for width in widths:
            ends = model_box(F(b), width)
            m = oracle.adj
            vertex = -(m[0][2] + F(ends[0][0]) * m[1][2]) / m[2][2]
            assert not ends[1][0] < vertex < ends[1][1]
            least = min(oracle.excess((1.0, ends[0][0], v)) for v in ends[1])
            got, shipped = limit.decide(_row(p, None, ends)), surface.passes(None, ends)
            assert got.within is False and oracle.excess(got.witness) > 0 and least > 0
            codes = round((ends[1][1] - ends[1][0]) / math.ulp(row[2])) + 1
            print(f"    B +- {width}, {codes} codes, least exact excess {float(least):+.2e}:"
                  f" shipped box test {shipped}, exact {got.within}")
            assert shipped or width == "1e-18"
            assert states(b, width) == ["pass", "pass"]

        # Boxes 1/8 of a half width inside the limit must be proved, and 1/8 across it refuted.
        edge = min(oracle.roots(F(a) / 4, F(0)), key=lambda v: abs(v - F(row[2])))
        outward = 1 if oracle((1, F(a) / 4, edge + F(1, 2**40))) > oracle((1, F(a) / 4, edge)) else -1
        margin = 16 * F(math.ulp(row[2])) * 2 ** (k + 2)
        near = {}
        for factor in (F(9, 8), F(7, 8)):
            center = edge * 2 ** (k + 2) - outward * margin * factor
            box = _row(p, None, model_box(center, margin))
            worst = max(oracle.excess(r) for r in product(*box.tolist()))
            assert limit.decide(box).within == (worst <= 0) == (factor > 1)
            near[center] = "pass" if factor > 1 else "violation"

        PredictionSurface.passes, seen = wire(p, limit)
        assert all(states(b, w) == ["violation", "violation"] for w in widths)
        assert all(states(c, margin) == ["pass", expected] for c, expected in near.items())
        PredictionSurface.passes = PASSES
        print(f"    wired: {len(widths)} boxes past the limit become violations; next to it, inside passes and"
              f" across is a violation; box tests {dict(seen)}")
        assert seen["exact"]


def check_cost():
    """Full quadratics in 5 and 6 factors with 53-bit codes."""
    rng = random.Random("cost")
    for m in (5, 6):
        pts = np.array([[rng.choice((-1, 0, 1)) * 0.7 + 0.1 * rng.random() for _ in range(m)] for _ in range(60)])
        pair = [(i, j) for i in range(m) for j in range(i, m)]
        x = np.column_stack((np.ones(60), pts, *(pts[:, i] * pts[:, j] for i, j in pair)))
        start = time.perf_counter()
        limit = LeverageLimit.from_rows(x)
        setup = time.perf_counter() - start
        for width in (1e-3, 0.03, 0.3):
            times, nodes, seen = [], [], Counter()
            for _ in range(40):
                c = np.array([0.0 if rng.random() < 0.2 else rng.uniform(-.6, .6) for _ in range(m)])
                axes = [(v - width, v + width) for v in c]
                box = np.array([(1.0, 1.0), *axes, *(_product(axes[i], axes[j], square=i == j) for i, j in pair)])
                start = time.perf_counter()
                got = limit.decide(box)
                times.append(1e3 * (time.perf_counter() - start))
                nodes.append(got.nodes)
                seen[got.within] += 1
            print(f"  p = {x.shape[1]}, setup {1e3 * setup:.0f} ms, half width {width}: {dict(seen)},"
                  f" median {sorted(times)[20]:.2f} ms, max {max(times):.2f} ms, at most {max(nodes)} nodes")


def check_screen():
    """Compare the factor threshold and exact decision at points."""
    seen = Counter()
    cases = [sign.fit(sign.natural(sign.pattern(i, 8), k)) for i in range(8) for k in (2, 8, 14, 20)]
    for q in cases:
        if isinstance(q, sign.Refusal):
            continue
        p = q.predictor
        error = prediction_covariance_error_bound(p.fit)
        if error is None:
            continue
        limit, oracle = LeverageLimit.from_rows(p.fit.x), sign.Oracle(p.fit.x.tolist())
        cut = limit.screen(error)
        target = (1 - error) * oracle.top * LIMIT
        assert F(cut) <= target < F(math.nextafter(cut, math.inf))
        for a in sign.QUERIES:
            for w in (F(-1, 10**6), F(-1, 10**10), F(1, 10**10), F(1, 10**6)):
                for root in oracle.roots(F(a) / 4, w):
                    row = [1.0, float(F(a) / 4), float(root)]
                    past, held = oracle.excess(row) > 0, sign.stored(p.fit, row)
                    quick = held <= F(cut)
                    exact = limit.decide(np.column_stack((row, row))).within
                    assert exact is (not past) and not (quick and past)
                    seen["past limit" if past else "within", "screen passes" if quick else "needs exact"] += 1
    print(" ", dict(seen))
    assert seen["within", "screen passes"] and seen["past limit", "needs exact"]


def check_inputs():
    x = np.array([[1, a, b] for a in (-1, 1) for b in (-1, 1)], float)
    limit = LeverageLimit.from_rows(x)
    assert limit.maximum == F(3, 4)
    full = np.array([[1, 1], [-1, 1], [-1, 1]], float)
    assert limit.decide(full).within is True  # Its corners are the four runs.
    # At A = 1, h = (2 + B²) / 4, so the limit is B² = 1 + 3·10⁻⁹, or B = 1 + 1.5·10⁻⁹ - 1.1·10⁻¹⁸.
    for b, expected in ((1.0000000014999, True), (1.0000000015001, False)):
        assert limit.decide(np.array([[1, 1], [1, 1], [0, b]])).within is expected
    # Three orthogonal columns: h = |x|² / 10¹⁰ and h_max = 1, so (10⁵, 3, 1) is exactly at the limit.
    tie = np.array([[1e5, 1e5], [3, 3], [1, 1]])
    square = LeverageLimit.from_rows(1e5 * np.eye(3))
    assert square.decide(tie).within is True
    tie[2, 1] = math.nextafter(1, 2)
    assert square.decide(tie).within is False
    tiny = 5e-324
    assert limit.decide(np.array([[1, 1], [-0.0, tiny], [-tiny, 1]])).within is True
    assert limit.decide(np.array([[1, 1], [-1e308, 1e308], [0, 0]])).within is False
    for bad in ([[1, 1], [0, math.nan], [0, 0]], [[1, 1], [0, math.inf], [0, 0]],
                [[1, 1], [1, 0], [0, 0]], [[1, 1], [0, 0]]):
        try:
            limit.decide(np.array(bad, float))
        except ValueError:
            continue
        raise AssertionError(bad)
    for bad in (x[:, [0, 1, 1]], x[:0], x * math.inf, x[:2], x.astype(int)):
        with np.errstate(invalid="ignore"):
            assert LeverageLimit.from_rows(bad) is None
    print("  hand-computed 2² limits, subnormal and huge endpoints, malformed boxes, singular designs")


SECTIONS = ("vertices", "edge", "hard", "cases", "ordinary", "cost", "screen", "inputs")


def main(names):
    failed = []
    for name in names or SECTIONS:
        start = time.process_time()
        print(f"== {name} ==", flush=True)
        try:
            globals()[f"check_{name}"]()
        except Exception:
            traceback.print_exc(file=sys.stdout)
            failed.append(name)
        print(f"[{time.process_time() - start:.1f} CPU s]", flush=True)
    print(f"FAILED: {failed}" if failed else "all assertions passed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
