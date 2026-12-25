"""Differential oracle for the shipped effects/fit/equipment_bounds.py.

Two references, neither using the module's helpers:
  shipped  EffectsPredictor.predict / EffectsDesign.row / EffectsOLS.centered_estimate at binary64
           codes inside the box (the stored-parameter contract: what the point check reports);
  exact    Fraction arithmetic on the same stored arrays. Endpoint comparisons are squared, so no
           root is taken; log-scale limits use Decimal.ln/exp at 60 digits, then widened.
A box that passes must pass at every sampled code under both. Boxes a few ulps wide are enumerated
completely. `ideal` compares with exact least squares from (x, y), which the module does not claim.
Usage: interval_oracle.py [trials] [seed]   (default 40 1; exit 1 on any unexpected result)
"""

import copy
import inspect
import math
import random
import sys
import types
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import product
from uuid import UUID

import numpy as np

from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.services.effects.fit import equipment_bounds as shipped
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.model import Scale, fit_study_effects
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.predictions import EffectsPredictor

INF = math.inf
BAD = ("outside_range", "hidden_extrapolation")


def step(x, n):
    for _ in range(abs(n)):
        x = math.nextafter(x, INF if n > 0 else -INF)
    return x


# ---------------------------------------------------------------- synthetic fits


def make(points, values, *, model="full_quadratic", scale=Scale.RAW, blocks=None, level=0.05):
    names = tuple("ABC"[: len(points[0])])
    units = [
        StudyUnit(str(i), blocks[i] if blocks else None,
                  dict(zip(names, map(str, p))), [float(v)], True, center=not any(p))
        for i, (p, v) in enumerate(zip(points, values, strict=True))
    ]
    fit = fit_study_effects(units, names, scale, test_level=level, power=0.8, model=model,
                            declared_numeric=names)
    if getattr(fit, "predictor", None) is None or fit.predictor.design.categorical:
        raise RuntimeError(f"no numeric predictor: {fit}")
    return fit.predictor


def fits(rng):
    noise = lambda n, s=1.0: [rng.gauss(0, s) for _ in range(n)]
    line = [(x,) for x in (-1, 0, 1) for _ in range(3)]
    grid = [*product((-1, 1), repeat=2), (1.5, 0), (-1.5, 0), (0, 1.5), (0, -1.5), *[(0, 0)] * 3]
    bb = [p for p in product((-1, 0, 1), repeat=3) if p.count(0) == 1] + [(0, 0, 0)] * 3
    yield "line", make(line, [2 * p[0] - p[0] ** 2 + e for p, e in zip(line, noise(9))])
    yield "offset", make(line, [1e9 + p[0] + e for p, e in zip(line, noise(9, 1e-3))])
    yield "grid", make(grid, [p[0] * p[1] + p[1] ** 2 + e for p, e in zip(grid, noise(11))])
    yield "grid-ln", make(grid, [math.exp(p[0] - p[1] + e) for p, e in zip(grid, noise(11, 0.2))],
                          scale=Scale.LOG)
    yield "bb", make(bb, [p[0] - p[2] ** 2 + e for p, e in zip(bb, noise(15))])
    two = [p for p in product((-1, 1), repeat=2) for _ in range(4)]
    yield "blocked", make(two, [p[0] + (i % 2) + e for i, (p, e) in enumerate(zip(two, noise(16)))],
                          model="two_factor_interactions", blocks=["u", "v"] * 8)


def abstract(rng, predictor, *, log):
    """Same design with arbitrary stored parameters."""
    fit = copy.copy(predictor.fit)
    p = len(fit.r_inv)
    size = 1.0 if log else 2.0 ** rng.choice((-1060, -500, -30, 0, 30, 400))
    signed = lambda n: np.array([rng.choice((-1, 0, 1, 1)) * rng.random() for _ in range(n)])
    fit._base = signed(p) * size
    if rng.random() < 0.5:  # columns that nearly cancel at a corner
        fit._base[0] = -math.fsum(fit._base[1:])
    fit._correction = signed(p) * size * 2.0**-50
    fit._precision = abs(signed(p)) * size * rng.choice((0, 1e-12, 0.3, 2))
    fit.r_inv = np.triu(signed(p * p).reshape(p, p)) * rng.choice((1e-170, 1e-3, 1, 8))
    fit.sd = rng.choice((0.0, 1e-9, 0.5)) * size
    fit.origin = rng.choice((0.0, -700.0, -744.5, -750.0, 650.0) if log else (0.0, size, -1e6 * size))
    fit.log_scale, fit.back = log, math.exp if log else float
    fit.leverage = np.array([1e6])
    return EffectsPredictor(predictor.design, fit, predictor.settings)


# ---------------------------------------------------------------- exact reference


class Exact:
    def __init__(self, predictor, critical):
        f = predictor.fit
        qs = lambda a: [Q(v) for v in a.tolist()]
        self.design, self.log, self.critical = predictor.design, f.log_scale, Q(critical)
        self.base, self.corr, self.prec = qs(f._base), qs(f._correction), qs(f._precision)
        self.r = [qs(column) for column in f.r_inv.T]
        self.sd, self.origin = Q(f.sd), Q(f.origin)

    def row(self, block, codes):
        d, row = self.design, [Q(1)]
        if d.blocked:
            row += [Q(int(level == block)) for level in d.variables[0][1:]]
        at = dict(zip(d.codes, map(Q, codes), strict=True))
        return row + [math.prod((at[v] for v in t), start=Q(1)) for t in d.terms[d.offset :]]

    def mean(self, row):
        value = sum(r * (b + c) for r, b, c in zip(row, self.base, self.corr, strict=True))
        return value if abs(value) > sum(abs(r) * p for r, p in zip(row, self.prec)) else Q(0)

    def passes(self, block, codes, a, b):
        row = self.row(block, codes)
        center = self.origin + self.mean(row)
        leverage = sum(sum(r * w for r, w in zip(row, col)) ** 2 for col in self.r)
        square = (self.critical * self.sd) ** 2 * (1 + leverage)
        ok = True
        if a is not None and not (self.log and a <= 0):
            gap = center - (ln(a, 1) if self.log else Q(a))
            ok &= gap > 0 and gap**2 > square
        if b is not None:
            if self.log and b <= 0:
                return False
            gap = (ln(b, -1) if self.log else Q(b)) - center
            ok &= gap > 0 and gap**2 > square
        return ok


def ln(x, side):
    """ln(x) moved toward the passing side, so rounding cannot invent a violation."""
    with localcontext(prec=60):
        value = Q(Decimal(x).ln())
    return value - side * Q(1, 10**50)


def exp(x):
    with localcontext(prec=60):
        value = Q(Decimal(x).exp())
    return value * (1 - Q(1, 10**55)), value * (1 + Q(1, 10**55))


# ---------------------------------------------------------------- checks: each yields failures


def interval(rng):
    e = rng.choice((0, 0, 0, -30, -511, -530, -1070, 200))
    a = rng.choice((0.0, 1.0, -1.0, rng.uniform(-2, 2))) * 2.0**e
    b = rng.choice((a, step(a, rng.randint(1, 5)), rng.uniform(-2, 2) * 2.0**e))
    return min(a, b), max(a, b)


def inside(rng, lo, hi, n=4):
    out = {lo, hi, 0.0 if lo <= 0 <= hi else lo}
    for k in range(1, 6):
        out |= {min(hi, step(lo, k)), max(lo, step(hi, -k))}
    return sorted(out | {min(hi, max(lo, rng.uniform(lo, hi))) for _ in range(n)})


def check_product(m, rng, n):
    for _ in range(n * 8):
        x, y, square = interval(rng), interval(rng), rng.random() < 0.5
        lo, hi = m._product(x, x if square else y, square=square)
        for a in inside(rng, *x):
            for b in [a] if square else inside(rng, *y, n=1):
                for v in (Q(a) * Q(b), a**2 if square else math.prod((a, b))):
                    if not lo <= v <= hi:
                        yield "product", x, y, square


def check_projection(m, rng, n):
    for _ in range(n * 4):
        p, k = rng.randint(1, 16), rng.randint(1, 4)
        w = np.array([[rng.uniform(-1, 1) * 2.0 ** rng.choice((0, 0, 20, -540)) for _ in range(p)]
                      for _ in range(k)])
        row = [interval(rng) for _ in range(p)]
        if rng.random() < 0.5:  # w·row cancels to rounding size at a point row
            row = [(v, v) for v in (rng.uniform(-1, 1) for _ in range(p))]
            row[-1] = (1.0, 1.0)
            w[:, -1] = [-math.fsum(a * r[0] for a, r in zip(line[:-1], row)) for line in w]
        lo, hi = m._projections(np.array(row), w)
        for i, line in enumerate(w.tolist()):
            ends = [sorted((Q(a) * Q(c), Q(a) * Q(d))) for a, (c, d) in zip(line, row)]
            if not lo[i] <= sum(e[0] for e in ends) <= sum(e[1] for e in ends) <= hi[i]:
                yield "projection exact", line, row
        for _ in range(3):
            v = np.array([rng.choice(ab) for ab in row])
            for dot in (w @ v, v @ w.T, np.array([line @ v for line in w])):
                if not ((lo <= dot) & (dot <= hi)).all():
                    yield "projection BLAS", w, row


def check_mean(m, rng, n):
    """Abstract stored columns whose zero threshold is comparable to the mean."""
    for _ in range(n * 20):
        fit, p = object.__new__(EffectsOLS), rng.randint(2, 6)
        fit._base = np.array([rng.uniform(-1, 1) for _ in range(p)])
        fit._correction = fit._base * rng.choice((0, 2.0**-52, -(2.0**-30)))
        fit._precision = np.array([rng.choice((0, 0.1, 1)) * rng.random() for _ in range(p)])
        row = [(1.0, 1.0)] + [tuple(sorted((rng.uniform(-1, 1), rng.uniform(-1, 1))))
                              for _ in range(p - 1)]
        lo, hi = m._mean_bounds(np.array(row), fit)
        base, corr, prec = ([Q(v) for v in w] for w in fit.centered_weights.tolist())
        for _ in range(12):
            v = [rng.choice((a, b, min(max(a, 0.0), b))) for a, b in row]
            value = sum(Q(x) * (b + c) for x, b, c in zip(v, base, corr))
            value *= abs(value) > sum(abs(Q(x)) * t for x, t in zip(v, prec))
            if not (lo <= value <= hi and lo <= fit.centered_estimate(np.array(v)) <= hi):
                yield "zero threshold", fit.centered_weights.tolist(), v


def check_exp(m, rng, n):
    fit = types.SimpleNamespace(origin=0.0, log_scale=True, back=math.exp)
    for _ in range(n * 4):
        v = min(709.0, rng.choice((0.1, 1, 30, 745.5)) * rng.uniform(-1, 1))
        lo, hi = m._endpoints(fit, (v, v), 0.0)
        a, b = exp(v)
        if not (lo <= a and b <= hi and lo <= math.exp(v) <= hi):
            yield "exp", v


def boxes(rng, predictor):
    ends = predictor.region.bounds
    kind = rng.choice(("ulps", "ulps", "point", "wide", "mixed"))
    box, points = [], []
    for lo, hi in ends:
        a = rng.choice((0.0, lo, hi, rng.uniform(lo, hi), rng.uniform(lo, hi), 1e-170 * hi))
        pick = kind if kind != "mixed" else rng.choice(("ulps", "point", "wide"))
        b = {"ulps": min(hi, step(a, 3)), "point": a, "wide": rng.uniform(lo, hi)}[pick]
        a, b = min(a, b), max(a, b)
        box.append((a, b))
        if pick == "wide":
            points.append([a, b, (a + b) / 2, *([0.0] if a < 0 < b else []), rng.uniform(a, b)])
        else:
            points.append(sorted({min(b, step(a, k)) for k in range(4)}))
    every = list(product(*points))
    return tuple(box), every if len(every) <= 64 else rng.sample(every, 64)


def check_passes(m, rng, n, base, seen):
    limit = lambda p, a, b: ResponseConstraint(
        p, AnalysisPlanResponseLimit(response_id=UUID(int=0), lower=a, upper=b))
    for t in range(n * 5):
        name, predictor = base[t % len(base)]
        if t % 3:
            predictor = abstract(rng, predictor, log=rng.random() < 0.4)
        block = rng.choice(predictor.design.variables[0]) if predictor.design.blocked else None
        box, points = boxes(rng, predictor)
        row = m._row(predictor, block, box)
        lo, hi = m._mean_bounds(row, predictor.fit)
        exact, wrong = Exact(predictor, 0), False
        reported = []
        for p in points:
            fixed = dict(zip(predictor.design.codes, p))
            r = predictor.design.row(fixed | ({0: block} if block is not None else {}))
            q = exact.row(block, p)
            wrong |= not all(a <= u <= b and a <= v <= b for (a, b), u, v in zip(row.tolist(), r, q))
            wrong |= not (lo <= predictor.fit.centered_estimate(r) <= hi)
            wrong |= not lo <= exact.mean(q) <= hi
            try:
                reported.append(predictor.predict(dict(zip(predictor.design.factors, p)), block=block))
            except OverflowError:
                reported.append(None)
        if wrong:
            yield "row or mean", name, box
        def accepted(a, b):
            try:
                with np.errstate(over="raise", invalid="raise"):
                    c = None if a is None and b is None else limit(predictor, a, b)
                    return m.PredictionSurface(predictor, c).passes(block, box)
            except (FloatingPointError, OverflowError):
                return False
        support = all(r is not None and r["support"]["status"] not in BAD for r in reported)
        opened = accepted(None, None)
        seen["support"] += opened
        if opened and not support:
            yield "support", name, box
        # Few-ulp boxes on real fits must be accepted, or refusing everything would look sound.
        narrow = support and t % 3 == 0 and all(b <= step(a, 3) for a, b in box)
        seen["narrow"] += narrow
        if narrow and not opened:
            yield "vacuous", name, box
        if None in reported:
            continue
        for key, ac in ("one_sided", predictor.one_sided_critical), ("prediction", predictor.fit.critical):
            low = min(r[key][0] for r in reported)
            high = max(r[key][1] for r in reported)
            if not (math.isfinite(low) and math.isfinite(high)):
                continue
            exact = Exact(predictor, ac)
            gap = max(abs(low), abs(high), high - low) * 1e-9
            for k in (0, 1, 2, 4, 16, None):
                a = step(low, -k) if k is not None else low - gap
                b = step(high, k) if k is not None else high + gap
                for x, y in ((a, None), (None, b)) if key == "one_sided" else ((a, b),):
                    if not accepted(x, y):
                        if narrow and k is None:
                            yield "vacuous", name, box, x, y
                        continue
                    seen["limit"] += 1
                    seen["log"] += predictor.fit.log_scale
                    if k == 0:  # contact with a reported endpoint must never pass
                        yield "contact", name, box, x, y
                    elif not all(exact.passes(block, p, x, y) for p in points):
                        yield "exact endpoint", name, box, x, y


def run(m, trials, base, seed, stop=False):
    seen = dict(support=0, limit=0, log=0, narrow=0)
    failures = []
    for check in (check_product, check_projection, check_mean, check_exp, check_passes):
        extra = (base, seen) if check is check_passes else ()
        for failure in check(m, random.Random(seed), trials, *extra):
            failures.append(failure)
            if stop:
                return failures, seen
    return failures, seen


# ---------------------------------------------------------------- false formulas

FALSE = {
    "square ignores zero": ("low = 0.0 if x[0] <= 0 <= x[1] else min(squares)", "low = min(squares)"),
    "product of like ends": ("[a * b for a in x for b in y]", "[a * b for a, b in zip(x, y)]"),
    "projection sign": ("np.minimum(low, high).sum", "low.sum"),
    "projection radius": ("radius = 4 *", "radius = 0 *"),
    "zero test omitted": ("if lo > largest[0] or hi < -largest[0]:", "if True:"),
    "largest threshold": ("float(smallest[0])", "float(largest[0])"),
    "absolute row": ("absolute[(row[:, 0] <= 0) & (row[:, 1] >= 0), 0] = 0", "pass"),
    "exp not widened": ("_down(_down(fit.back(left))), _up(_up(fit.back(right)))",
                        "fit.back(left), fit.back(right)"),
    "mean variance only": ("math.hypot(error, fit.sd)", "error"),
    "leverage unchecked": ("if not leverage <= region.leverage_limit:", "if False:"),
    "one-sided for range": ("if self.constraint.critical != fit.critical:\n            left, right = "
                            "_endpoints(fit, centered, _up(self.constraint.critical * radius))",
                            "if True:\n            left, right = _endpoints(fit, centered, "
                            "_up(predictor.one_sided_critical * radius))"),
    "never passes": ("return (a is None or left > a) and (b is None or right < b)", "return False"),
    "block ignored": ("float(level == block)", "0.0"),
}


def mutant(name):
    source, (old, new) = inspect.getsource(shipped), FALSE[name]
    assert source.count(old) == 1, name
    module = types.ModuleType("false_formula")
    sys.modules[module.__name__] = module
    exec(source.replace(old, new), module.__dict__)
    return module


# ---------------------------------------------------------------- scope probes (no failure count)


def ideal():
    """At A = -5e-13 the reported mean is zeroed, so exact least squares lies lower.

    By hand: cell means are -1, 0, 1, so the fit is y = A with residuals of 1 (RSS 6, df 3), and
    leverage is half the sum of squared Lagrange weights at -1, 0 and 1."""
    points, values = [(x,) for x in (-1, 0, 1) for _ in (0, 1)], [-2, 0, -1, 1, 0, 2]
    p, code = make(points, values), -5e-13
    x = Q(code)
    leverage = ((x * x - x) ** 2 / 4 + (1 - x * x) ** 2 + (x * x + x) ** 2 / 4) / 2
    square = Q(p.one_sided_critical) ** 2 * Q(6, 3) * (1 + leverage)
    got = p.predict({"A": code})
    a = step(got["one_sided"][0], -64)
    c = ResponseConstraint(p, AnalysisPlanResponseLimit(response_id=UUID(int=0), lower=a))
    gap = x - Q(a)
    return (shipped.PredictionSurface(p, c).passes(None, ((code, code),)), got["estimate"],
            float(x), gap > 0 and gap**2 > square)


def negative_critical(level):
    """test_level > 0.5 makes the one-sided critical negative, so radius bounds the wrong side.

    The limit sits just above the reported upper end at the minimum, x = 0.3."""
    points = [(x,) for x in (-1, 0, 1) for _ in (0, 1)]
    values = [4 * (p[0] - 0.3) ** 2 + e for p, e in zip(points, (-1, 1) * 3)]
    p = make(points, values, level=level)
    a = min(p.predict({"A": 0.3})["one_sided"]) + 1e-6
    c = ResponseConstraint(p, AnalysisPlanResponseLimit(response_id=UUID(int=0), lower=a))
    end = check_equipment_setting(p, [c], {"A": "0"}, half_widths={"A": "1"})
    point = check_equipment_setting(p, [c], {"A": "0.3"}, half_widths={"A": "0"})
    return p.one_sided_critical, end["center"]["status"], end["tolerance"]["status"], \
        point["center"]["status"]


def main():
    trials, seed = map(int, (sys.argv[1:] + ["40", "1"][len(sys.argv) - 1 :]))
    base = list(fits(random.Random(seed)))
    failures, seen = run(shipped, trials, base, seed)
    print(f"shipped {shipped.__file__}\n  failures={len(failures)} accepted={seen}")
    for failure in failures[:5]:
        print("  ", failure)
    good = not failures and all(seen.values())
    for name in FALSE:
        caught, _ = run(mutant(name), trials, base, seed, stop=True)
        good &= bool(caught)
        print(f"  false formula {name!r}: {'caught by ' + caught[0][0] if caught else 'MISSED'}")
    accepted, estimate, mean, exact = ideal()
    print(f"  ideal: passes={accepted} reported={estimate} exact={mean:.3g} exact_passes={exact}")
    for level in (0.05, 0.7):
        critical, center, box, point = negative_critical(level)
        print(f"  test_level={level} one-sided critical={critical:.3g} center={center} "
              f"box={box} point 0.3={point}")
        good &= level > 0.5 or not (box == "pass" and point != "pass")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
