"""Check production `efficiency` against an exact oracle, exhaustive rivals and source mutants.

cases() yields (Case, Expected | None); None means withheld. The oracle follows design-planner.md
with Fractions alone, taking L(G) as the largest tr(GN) over the rivals' vertices N = H + k x x'.
"""

import os
import random
import types
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction as Q
from itertools import combinations, combinations_with_replacement, product
from math import inf, lcm, ldexp, nextafter
from pathlib import Path
from uuid import UUID

import numpy as np

from app.services import exact_design
from app.services.design_planner import certificates

QUAD = "full_quadratic"


@dataclass(frozen=True)
class Case:
    name: str
    design: tuple  # prior rows, then the k free runs, then reserved centers
    pool: tuple
    predictions: tuple
    target: int
    existing: int = 0
    centers: int = 0
    model: str = "main_effects"

    def parts(self):  # fixed rows, free runs
        rows, last = self.design, len(self.design) - self.centers
        return rows[: self.existing] + rows[last:], rows[self.existing : last]


@dataclass(frozen=True)
class Expected:
    exact: tuple  # D, I, c as Fractions
    lower: tuple  # largest binary64 at or below each
    counts: tuple  # pool label, pool size, fixed runs, added runs


def gram(rows, p, weights=None):
    total = [[Q(0)] * p for _ in range(p)]
    for x, w in (Counter(rows) if weights is None else dict(zip(rows, weights))).items():
        x = [Q(v) for v in x]
        total = [[t + w * a * b if a and b else t for t, b in zip(r, x)] for r, a in zip(total, x)]
    return total


def plus(a, b):
    return [[u + v for u, v in zip(r, s)] for r, s in zip(a, b)]


def mean_square(rows, p):
    return [[v / len(rows) for v in r] for r in gram(rows, p)]


def solve(a, b):
    """Reduce [a | b] with row pivoting: determinant and one solution, None if inconsistent."""
    p, m, det, where = len(a), [r + s for r, s in zip(a, b)], Q(1), []
    for col in range(p):
        top = len(where)
        pick = next((r for r in range(top, p) if m[r][col]), None)
        if pick is None:
            det = Q(0)
            continue
        det *= m[pick][col] * (1 if pick == top else -1)
        m[top], m[pick] = m[pick], m[top]
        m[top] = [v / m[top][col] for v in m[top]]
        for r in range(p):
            if r != top and m[r][col]:
                m[r] = [v - m[r][col] * u for v, u in zip(m[r], m[top])]
        where.append(col)
    if any(any(r[p:]) for r in m[len(where) :]):
        return det, None
    at = dict(zip(where, m))
    return det, [at[i][p:] if i in at else [Q(0)] * len(b[0]) for i in range(p)]


def eye(p):
    return [[Q(i == j) for j in range(p)] for i in range(p)]


def trace(a, b):
    return sum((x * y for r, s in zip(a, zip(*b)) for x, y in zip(r, s)), Q(0))


def times(a, b):
    return [[sum((x * y for x, y in zip(r, c)), Q(0)) for c in zip(*b)] for r in a]


def below(r):
    """Largest binary64 <= r for r >= 0, from integer division alone."""
    n, d = r.numerator, r.denominator
    shift = min(1074, 54 - n.bit_length() + d.bit_length())
    while (q := (n << max(shift, 0)) // (d << max(-shift, 0))) >= 2**53:
        shift -= 1
    return ldexp(q, -shift)


def oracle(c):
    p = len(c.design[0])
    if p * p * (len(c.design) + len(c.pool) + len(c.predictions)) > 10**6:
        return None
    entries = [Q(v) for row in c.design + c.pool for v in row]
    if p * int(max(map(abs, entries)) * lcm(*(v.denominator for v in entries))).bit_length() > 2048:
        return None
    det, inverse = solve(gram(c.design, p), eye(p))
    if not det:
        return None
    fixed, runs = c.parts()
    h, w = gram(fixed, p), mean_square(c.predictions, p)
    vertices = [plus(h, gram([x], p, [len(runs)])) for x in dict.fromkeys(c.pool)]
    column = [[r[c.target]] for r in inverse]
    ratios = (
        (Q(p), inverse),
        (trace(inverse, w), times(times(inverse, w), inverse)),
        (inverse[c.target][c.target], times(column, [[r[0] for r in column]])),
    )
    exact = tuple(top / max(trace(g, n) for n in vertices) for top, g in ratios)
    counts = "quadratic_grid" if c.model == QUAD else "corners", len(c.pool), len(fixed), len(runs)
    return Expected(exact, tuple(map(below, exact)), counts)


def row(point, model="main_effects", blocks=()):
    pairs = [a * b for a, b in combinations(point, 2)] if model != "main_effects" else []
    squares = [v * v for v in point] if model == QUAD else []
    return (1.0, *point, *pairs, *squares, *blocks)


def grid(factors, model):
    return tuple(product((-1.0, 0.0, 1.0) if model == QUAD else (-1.0, 1.0), repeat=factors))


def scalar(name, prior, runs, centers, pool):
    """One column: every bound is exactly (H + sum x^2) / (H + k max x^2)."""
    rows, points = (tuple((float(v),) for v in r) for r in ((*prior, *runs, *centers), pool))
    return Case(name, rows, points, ((1.0,),), 0, len(prior), len(centers))


def coded(rng, index):
    """Rows shaped like the caller's, with an optional prior-block indicator."""
    f, model = 1 + index % 3, ("main_effects", "two_factor_interactions", QUAD)[index // 3 % 3]
    existing, centers = (rng.randrange(1, 5) if index % 4 else 0), index // 2 % 3
    zero, origin = (0.0,) * (index % 2 and existing > 0), (0.0,) * f
    width = len(row(origin, model))

    def points(count):
        levels = (-1.0, 1.0, -1.0, 1.0, 0.0, 0.1, -0.3, 1 / 3, -0.7)
        return [tuple(rng.choice(levels) for _ in range(f)) for _ in range(count)]

    def rows(at):
        return tuple(row(x, model, zero) for x in at)

    prior, runs = points(existing), points(width + rng.randrange(3))
    marks = [(1.0 - i % 2,) * len(zero) for i in range(existing)]
    design = tuple(map(row, prior, [model] * existing, marks)) + rows(runs + [origin] * centers)
    predictions = rows([*product((-1.0, 1.0), repeat=f), origin])
    pool = rows(sorted({*grid(f, model), *runs}))
    target = 1 + rng.randrange(width - 1)
    return Case(f"coded-{index}", design, pool, predictions, target, existing, centers, model)


def loose(rng, index):
    """Arbitrary finite entries over 2^-24..2^24 with no intercept."""
    p, centers = 1 + index % 5, index % 3

    def draw(count):
        return tuple(tuple(ldexp(rng.uniform(-1, 1), rng.randrange(-24, 25)) for _ in range(p)) for _ in range(count))

    pool = draw(p + 2)
    design = draw(p - 1) + tuple(rng.choices(pool, k=2 + index % 4)) + draw(1) * centers
    return Case(f"loose-{index}", design, pool, draw(3), index % p, p - 1, centers)


def cases():
    """Yield every (Case, Expected | None) in a fixed order."""
    rng = random.Random(1224)
    big, half, inside = 2.0**27, 2.0**26, (1.0, 1 - 2.0**-53)
    line = tuple(row((v,)) for v in (-1.0, 0.0, 1.0))
    basis, big_row, unit = tuple(map(tuple, np.eye(25).tolist())), (2.0**1000, 0.0), (0.0, 1.0)
    chosen = [
        Case("hand-line", (line[1], line[2]), line, line, 1),
        scalar("hand-prior", [1], [1], [], [1, 2]),
        scalar("hand-center", [1], [1], [3], [1, 2]),
        # Exact, halfway with the even neighbor below then above, just under 1.
        scalar("dyadic-3/4", [1, 1, 1], [0], [], [0, 1]),
        scalar("tie-down", [], [big - 1], [], [big, big - 1]),
        scalar("tie-up", [half], [half - 1, half - 3, half - 5], [], [half, half - 1, half - 3, half - 5]),
        scalar("under-one", [2.0**60], [1], [], [1, 1.5]),
        scalar("subnormal-to-zero", [], [3 * 2.0**-539], [], [3 * 2.0**-539, 1]),
        Case("one-ulp-inside", (line[0], inside), (*line, inside), line, 1),
        # Floating elimination of this Gram matrix loses its determinant 2^-106.
        Case("near-singular", (line[2], inside), (line[2], inside), line, 1),
        # Prior rows with more leverage than anything in the pool.
        Case("prior-outside", ((1.0, 9.0), (1.0, -5.0), *line[:2], line[2]), line, line, 1, 2, 1),
        # At and just over p * bits = 2048, then p^2 * rows = 10^6.
        scalar("bits-p1-at", [], [2.0**1023], [], [2.0**1023, 2.0**-1024]),
        scalar("bits-p1-over", [], [2.0**1023], [], [2.0**1023, 2.0**-1025]),
        Case("bits-p2-at", (big_row, unit), ((2.0**1000, 2.0**-23), unit), line, 1),
        Case("bits-p2-over", (big_row, unit), ((2.0**1000, 2.0**-24), unit), line, 1),
        Case("rows-at", basis, basis, basis * 62, 3),
        Case("rows-over", basis, basis, basis * 62 + basis[:1], 3),
    ]
    chosen += [coded(rng, i) for i in range(54)] + [loose(rng, i) for i in range(30)]
    for case in chosen:
        yield case, oracle(case)


def record(case, expected):
    """JSON-ready n/d text. A withheld case has no exact, lower or counts."""

    def text(rows):
        return [[str(Q(v)) for v in r] for r in rows]

    out = vars(case) | {f: text(getattr(case, f)) for f in ("design", "pool", "predictions")}
    if expected:
        exact, lower = text((expected.exact, expected.lower))
        out |= dict(exact=exact, lower=lower, counts=expected.counts)
    return out


def caller_shaped(c):
    """What preview.py guarantees: coded full-rank rows, intercept, free runs from a distinct pool."""
    p, runs = len(c.design[0]), c.parts()[1]
    return (
        all(r[0] == 1 and max(map(abs, r)) <= 1 for r in c.design + c.pool + c.predictions)
        and 0 < len(runs) and set(runs) <= set(c.pool) and len(set(c.pool)) == len(c.pool)
        and not any(any(r[1:]) for r in c.design[len(c.design) - c.centers :])
        and 1 <= c.target < p and solve(gram(c.design, p), eye(p))[0] > 0
    )


def run(function, c):
    """Bounds and counts, None when withheld, or the name of the exception."""
    arrays = [np.array(rows, dtype=float) for rows in (c.design, c.pool, c.predictions)]
    for a in arrays:
        a.setflags(write=False)
    try:
        r = function(*arrays, c.target, c.existing, c.centers, c.model)
    except Exception as error:
        return type(error).__name__
    return r and (
        (r.d_efficiency_lower_bound, r.i_efficiency_lower_bound, r.c_efficiency_lower_bound),
        (r.pool, r.pool_size, r.fixed_count, r.added_count),
    )


def agrees(got, e):
    return got == (e and (e.lower, e.counts))


def rivals(h, pool, k, parts, w, target):
    """Yield det N, tr(N^-1 W) and the target variance for every weighting in steps of 1/parts."""
    p, last = len(h), k * parts + len(pool) - 1
    for bars in combinations(range(last), len(pool) - 1):
        weights = [Q(b - a - 1, parts) for a, b in zip((-1, *bars), (*bars, last))]
        n = plus(h, gram(pool, p, weights))
        det, inverse = solve(n, eye(p))
        if det:
            yield det, trace(inverse, w), inverse[target][target]
        else:  # A singular rival can still estimate the target.
            z = solve(n, [[Q(i == target)] for i in range(p)])[1]
            yield det, inf, z[target][0] if z else inf


def tiny():
    """Name, prior, centers, pool, k, parts, predictions, target."""
    line, square = ([row(x) for x in grid(f, "")] for f in (1, 2))
    line.insert(1, row((0.0,)))
    curve = [row((v,), QUAD) for v in (-1.0, -0.5, 0.25, 1.0)]
    cross = [row(x, "2fi") for x in grid(2, "")]
    block, origin = [(*r, 0.0) for r in line], [row((0.0,), QUAD)]
    yield "scalar", [(1.0,)], [(0.5,)], [(1.0,), (2.0,), (3.0,)], 2, 6, [(1.0,)], 0
    yield "line", [], [], line, 3, 6, line, 1
    yield "line+fixed", [row((0.5,))], [line[1]], line, 2, 8, line, 1
    yield "block", [(1.0, 1.0, 1.0), (1.0, -1.0, 1.0)], [block[1]], block, 2, 6, block, 1
    yield "quadratic", [], [], curve, 3, 4, curve, 2
    yield "quadratic+fixed", origin, origin, curve, 3, 3, curve, 1
    yield "square", [], [], square, 3, 3, square, 2
    yield "interaction", [], [], cross, 5, 2, cross, 3


def exhaustive(mutants):
    """Compare each design with its best rival. Return counts and unsound mutants."""
    counts, unsound = Counter(), set()
    for name, prior, centers, pool, k, parts, predictions, target in tiny():
        p = len(pool[0])
        w, power = mean_square(predictions, p), (p, 1, 1)
        found = list(rivals(gram(prior + centers, p), pool, k, parts, w, target))
        best = [f(column) for f, column in zip((max, min, min), zip(*found))]
        counts += Counter(pools=1, rivals=len(found), singular_rivals=sum(r[0] == 0 and r[2] < inf for r in found))
        for runs in combinations_with_replacement(pool, k):
            design = (*prior, *runs, *centers)
            c = Case(name, design, tuple(pool), predictions, target, len(prior), len(centers))
            det, inverse = solve(gram(c.design, p), eye(p))
            e = oracle(c)
            assert (e is None) == (det == 0) and agrees(run(certificates.efficiency, c), e), (name, runs)
            if e is None:
                counts["singular_designs"] += 1
                continue
            counts += Counter(designs=1, pairs=len(found))
            # The D ratio is compared through its p-th power to stay rational.
            truth = (det / best[0], best[1] / trace(inverse, w), best[2] / inverse[target][target])
            for r, b, m, t in zip(e.exact, e.lower, power, truth):
                assert Q(b) <= r and r**m <= t <= 1, (name, runs)
                counts += Counter(attained=r**m == t, attained_below_one=r**m == t < 1)
            for label in mutants.keys() - unsound:
                got = run(mutants[label], c)
                if isinstance(got, tuple) and any(Q(b) ** m > t for b, m, t in zip(got[0], power, truth)):
                    unsound.add(label)
    return counts, unsound


# Name, text that must occur once across both source files, replacement
MUTANTS = [
    ("nearest rounding", "rounded > exact", "False"),
    ("always step down", "rounded > exact", "True"),
    ("drop prior rows", "rows[:existing]", "rows[:0]"),
    ("drop centers", "rows[n - centers : n]", "rows[:0]"),
    ("drop H", "(gradient * prior).sum() +", ""),
    ("drop k", "k * peak", "peak"),
    ("k ignores centers", "n - existing - centers", "n - existing"),
    ("least leverage", ".max()", ".min()"),
    ("pool includes design", "candidates = rows[n:]", "candidates = rows"),
    ("skip a pool row", "candidates = rows[n:]", "candidates = rows[n + 1 :]"),
    ("I moment from design", "grid.T @ grid", "rows[:n].T @ rows[:n]"),
    ("c uses intercept", "adj[:, target]", "adj[:, 0]"),
    ("rows to 12 decimals", "np.vstack((design, pool))", "np.vstack((design, pool)).round(12)"),
    ("row limit strict", "> 1_000_000", ">= 1_000_000"),
    ("row limit loose", "> 1_000_000", "> 1_001_000"),
    ("bit limit strict", "> 2048", ">= 2048"),
    ("bit limit loose", "> 2048", "> 2050"),
    ("bit limit ignores p", "p * max(abs(rows)", "max(abs(rows)"),
    ("scale by least", "max(d for", "min(d for"),
    ("accept zero pivot", "pivot <= 0", "pivot < 0"),
    ("inexact division", "// previous", "// (previous if p > 6 else 1)"),
]
# This rewrite keeps the behavior, so it must pass.
NEUTRAL = ("no gcd", "math.gcd(determinant, *adj.flat)", "1")


def build(name, old, new):
    source = [Path(f.__file__).read_text() for f in (certificates, exact_design)]
    assert sum(text.count(old) for text in source) == 1, f"stale mutant: {name}"
    scope = types.ModuleType("mutant").__dict__
    for text in source:  # The second file replaces the helpers the first one imports.
        exec(compile(text.replace(old, new), name, "exec"), scope)
    return scope["efficiency"]


def captured():
    """Arguments preview.py passes for initial, follow-up, new-block and repair requests."""
    os.environ.setdefault("DATABASE_URL", "postgresql+psycopg:///unused")
    from app.schemas.design_planner import PlannerFactor, PlannerRequest
    from app.services.design_planner import preview
    from app.services.design_planner.snapshot import PlanningRow, PlanningSnapshot

    ids, seen = [UUID(int=i) for i in range(1, 30)], []

    def spy(*args):
        rows = [tuple(map(tuple, a.tolist())) for a in args[:3]]
        seen.append(Case(f"captured-{len(seen)}", *rows, *args[3:]))
        return certificates.efficiency(*args)

    def ask(factors, count, centers, values=(), blocks="", lost=(), low="-1", high="1", **extra):
        axes = [PlannerFactor(factor_id=i, low=low, high=high) for i in ids[:factors]]
        body = dict(factors=axes, count=count, centers=centers, capacity=128, noise=1, effect=1, term=ids[:1])
        past = tuple(PlanningRow(ids[i], (Decimal(v),), blocks[i], False, False, i in lost, ids[-1 - i])
                     for i, v in enumerate(values))
        extra |= dict(response_id=ids[2], block_label="B") if past else {}
        request = PlannerRequest.model_validate(body | extra)
        preview.compare_designs(request, "v1", PlanningSnapshot(len(past), past, "raw" if past else None))

    preview.efficiency = spy
    decimals = dict(low="0.1", high="0.7")
    ask(2, 6, 2, model="two_factor_interactions", **decimals)
    ask(4, 13, 1)
    ask(2, 11, 2, model=QUAD, term=ids[:1] * 2, **decimals)
    ask(1, 3, 1, ["0.1", "0.7", "0.25", "0.4"], "AAAA", **decimals)
    ask(1, 2, 0, [-1, 1] * 3 + [1, 1], "AABBBBBB", (6, 7))
    ask(1, 1, 0, [-1, 1, -1, 1, 0], "BBBBB", (4,))
    preview.efficiency = certificates.efficiency
    return seen


def side(r):
    near = r.numerator / r.denominator
    return "exact" if near == r else "nearest_above" if near > r else "nearest_below"


def rounding():
    """`_down` at, beside and between binary64 neighbors, unreduced and subnormal."""
    rng, tally, gap = random.Random(53), Counter(), 2**70
    for _ in range(200):
        m, scale = rng.randrange(2**52, 2**53), 3 ** rng.randrange(4)
        for part, exponent in product((0, 1, gap // 2 - 1, gap // 2, gap // 2 + 1, gap - 1), (53, 1113)):
            n, d = (m * gap + part) * scale, gap * 2**exponent * scale
            r, got = Q(n, d), certificates._down(n, d)
            assert got == below(r) and Q(got) <= r < Q(nextafter(got, inf))
            tally[side(r)] += 1
    return tally


def main():
    hand = {"hand-line": (Q(1, 5), Q(7, 60), Q(1, 9)), "hand-prior": (Q(2, 5),) * 3,
            "hand-center": (Q(11, 14),) * 3, "dyadic-3/4": (Q(3, 4),) * 3}
    floors = {"tie-down": 1 - Q(1, 2**26), "tie-up": 1 - Q(18 * 2**26 - 34, 2**54),
              "under-one": 1 - Q(1, 2**53), "subnormal-to-zero": 0}
    real = [(c, oracle(c)) for c in captured()]
    assert all(caller_shaped(c) for c, _ in real)
    data = real + list(cases())
    for c, e in data:
        got = run(certificates.efficiency, c)
        assert agrees(got, e), (c.name, got, e)
        assert not e or e.exact == hand.get(c.name, e.exact), c.name
        assert not e or e.lower[0] == floors.get(c.name, e.lower[0]), c.name
    shaped = [caller_shaped(c) for c, _ in data]
    fixed = Counter((c.existing > 0, c.centers > 0) for c, _ in data)
    print("captured", len(real), "all", len(data), "caller-shaped", sum(shaped),
          "withheld", sum(e is None for _, e in data), "prior, centers", dict(fixed))
    print("bounds", Counter(side(r) for _, e in data if e for r in e.exact), "_down", rounding())
    mutants = {m[0]: build(*m) for m in MUTANTS}
    counts, unsound = exhaustive(mutants)
    print("exhaustive", dict(counts))
    for name, f in [(NEUTRAL[0], build(*NEUTRAL)), *mutants.items()]:
        got = [run(f, c) for c, _ in data]
        hits = [i for i, (_, e) in enumerate(data) if not agrees(got[i], e)]
        assert (name in mutants) == bool(hits), name
        print(f"  {name:20} rejected {len(hits):3}, raised {sum(isinstance(got[i], str) for i in hits):2},",
              f"caller {sum(shaped[i] for i in hits):2}", "unsound" * (name in unsound))
    print("mutants killed", len(mutants), "unsound", len(unsound))


if __name__ == "__main__":
    main()
