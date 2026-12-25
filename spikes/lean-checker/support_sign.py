"""Can shipped support() or tolerance() accept a setting that the contract calls hidden extrapolation?

python support_sign.py COMMAND
    scan 40                    wrong acceptances by k on 6 and 8 runs
    large 20 1 2 3 4 6 8 16    interval bound by repeat count
    cases [small|gated|ungated]
    box 1 8 512 22 3 12582910.866281418194734352    public tolerance check, 4,096 runs

Contract: supported needs h <= h_max (1 + 10⁻⁹), h = x (XᵀX)⁻¹ xᵀ. Shipped code accepts when
    h (1 + e_factor)(1 + e_query) <= h_max (1 + e_Q)(1 + 10⁻⁹),
e_factor: stored inverse QR factor, summed exactly, against (XᵀX)⁻¹
e_query:  binary64 row @ r_inv and sum of squares, against the exact sum
e_Q:      largest squared row norm of the computed Q, against the exact h_max
A wrong acceptance needs (1 + e_Q) / ((1 + e_factor)(1 + e_query)) > 1 and a setting in that gap.

Designs: main effects, A in -4..4, B = 2^k A + e, e small integers and zero at A = -4 and 4.
Centers are 0 and half ranges 4 and 2^(k+2), so every training code is exact in binary64 and the
oracle needs no assumption about coding. Queries are decimal text in planned units: A is fixed,
and B solves h(A, B) = h_max (1 + 10⁻⁹)(1 + w) in 80-digit decimal before rounding to text.
"""

import math
import random
import sys
import time
from collections import Counter, defaultdict
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from uuid import UUID

import numpy as np
from app.schemas.study_effects import ResponseEffects
from app.services.effects.fit import (
    Refusal, Scale, StudyEffectsDesign, StudyUnit, check_equipment_setting, fit_effects_design,
    named_prediction,
)
from app.services.effects.fit.equipment_bounds import PredictionSurface, _projections
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from app.services.effects.fit.predictions import EffectsPredictor

LIMIT = 1 + F(1, 10**9)
MATERIAL = F(1, 10**12)  # Smaller excesses are rounding at the limit itself. Counted separately.
SUPPORTED = ("tested", "untested")
RESPONSE = ResponseEffects.model_construct(response_id=UUID(int=1), inputs_digest="0" * 64)
IDS = {"A": UUID(int=10), "B": UUID(int=11)}
QUERIES = ("-2.5", "-1", "0.5", "1.5", "3")


# Designs and production fit
def pattern(i, n, copies=1):
    rng = random.Random(f"sign/{i}/{n}")
    while True:
        rows = [(-4, 0), (4, 0)] + [(rng.randint(-3, 3), rng.randint(-2, 2)) for _ in range(n - 2)]
        moments = np.array([[1, a, e] for a, e in rows])
        if np.linalg.matrix_rank(moments) == 3:
            break
    rng.shuffle(rows)
    return rows * copies


def natural(rows, k):
    return [(str(a), str(2**k * a + e)) for a, e in rows]


def fit(points):
    """The authored number coding path, as in support_repro.fit(number=True)."""
    units = [StudyUnit(f"{i:05d}", None, dict(zip("AB", p)), [float(i * 7 % 5)], True)
             for i, p in enumerate(points)]
    design = StudyEffectsDesign(units, "AB", "main_effects", numeric_factors="AB")
    return fit_effects_design(design, [u.responses for u in design.units], Scale.RAW,
                              max_cells=None, test_level=0.05, power=0.8, declared_numeric="AB")


# Rational oracle, using no shipped arithmetic
class Oracle:
    """h(x) = x adj(G) xᵀ / det(G) in integers, for three columns."""

    def __init__(self, rows, copies=1):
        rows, self.copies = [[F(v) for v in r] for r in rows], copies
        self.scale = math.lcm(*(v.denominator for r in rows for v in r))
        z = [[int(v * self.scale) for v in r] for r in rows]
        g = [[sum(r[i] * r[j] for r in z) for j in range(3)] for i in range(3)]
        self.adj = [[g[(i + 1) % 3][(j + 1) % 3] * g[(i + 2) % 3][(j + 2) % 3]
                     - g[(i + 1) % 3][(j + 2) % 3] * g[(i + 2) % 3][(j + 1) % 3]
                     for j in range(3)] for i in range(3)]
        self.det = sum(g[0][j] * self.adj[0][j] for j in range(3))
        self.top = max(self(r) for r in {tuple(r) for r in rows})

    def __call__(self, row):
        row = [F(v) for v in row]
        d = math.lcm(*(v.denominator for v in row))
        z = [int(v * d) for v in row]
        value = sum(self.adj[i][j] * z[i] * z[j] for i in range(3) for j in range(3))
        return F(value * self.scale**2, d * d * self.det * self.copies)

    def excess(self, row):
        """Relative distance past the contract limit. Positive means hidden extrapolation."""
        return self(row) / (self.top * LIMIT) - 1

    def roots(self, a, w):
        """Both coded B with h(1, a, B) = h_max (1 + 10⁻⁹)(1 + w)."""
        m, s = self.adj, F(self.scale**2, self.det * self.copies)
        qa, qb = m[2][2] * s, (m[0][2] + m[1][2] * a) * s
        qc = (m[0][0] + 2 * m[0][1] * a + m[1][1] * a * a) * s - self.top * LIMIT * (1 + w)
        disc = qb * qb - qa * qc
        if disc < 0:
            return []
        with localcontext(prec=80):
            root = F((D(disc.numerator) / D(disc.denominator)).sqrt())
        return [(-qb - root) / qa, (-qb + root) / qa]


def decimal_leverage(rows, row):
    """Second oracle: modified Gram-Schmidt twice in 120-digit decimal."""
    with localcontext(prec=120):
        def dec(v):
            return D(F(v).numerator) / D(F(v).denominator)
        q = [[dec(r[j]) for r in rows] for j in range(3)]
        y, total = [dec(v) for v in row], D(0)
        for j in range(3):
            for i in list(range(j)) * 2:
                c = sum(u * v for u, v in zip(q[i], q[j]))
                q[j] = [v - c * u for u, v in zip(q[i], q[j])]
                y[j] -= c * y[i]
            norm = sum(v * v for v in q[j]).sqrt()
            q[j], y[j] = [v / norm for v in q[j]], y[j] / norm
            total += y[j] ** 2
        return total


def second(points, a, b):
    """Oracle.excess again in planned units. Affine coding leaves leverage unchanged."""
    plain = [(1, int(u), int(v)) for u, v in points]
    top = max(decimal_leverage(plain, r) for r in set(plain))
    return F(decimal_leverage(plain, (1, F(a), F(b)))) / (F(top) * LIMIT) - 1


# Error anatomy
def text(value, digits):
    """Round an exact number to decimal text in planned units."""
    with localcontext(prec=60):
        return f"{(D(value.numerator) / D(value.denominator)).quantize(D(1).scaleb(-digits)):f}"


def coded(a, b, k):
    """The two codes as production forms them from decimal text."""
    return float(D(a) / 4), float(D(b) / 2 ** (k + 2))


def stored(ols, row):
    u = [[F(v) for v in r] for r in ols.r_inv.tolist()]
    return sum(sum(F(v) * r[j] for v, r in zip(row, u)) ** 2 for j in range(3))


def anatomy(ols, oracle, row):
    """Exact error ratios, then: which errors suffice alone, and which are necessary."""
    h, held = oracle(row), stored(ols, row)
    e = {"factor": held / h, "query": F(ols.prediction_leverage(np.array(row))) / held,
         "Q": F(float(ols.leverage.max())) / oracle.top}

    def accepted(factor, query, q):
        return h * factor * query <= oracle.top * q * LIMIT

    alone = {s for s in e if accepted(*(e[t] if t == s else 1 for t in e))}
    needed = {s for s in e if not accepted(*(1 if t == s else e[t] for t in e))}
    return e, alone, needed


def show(e):
    return ", ".join(f"{s} {float(v - 1):+.2e}" for s, v in e.items())


def condition(x):
    return np.linalg.cond(x / np.linalg.norm(x, axis=0))


# Public paths
def by_text(p, a, b):
    setting = [f"{IDS['A']}:{a}", f"{IDS['B']}:{b}"]
    return named_prediction(RESPONSE, p, None, IDS, setting, None).prediction.support


def equipment(p, a, b, width_a="0", width_b="0"):
    got = check_equipment_setting(p, [], {"A": a, "B": b}, half_widths={"A": width_a, "B": width_b})
    return got["center"], got["tolerance"]


def search(ols, oracle, k, accepts, exponents):
    """Yield accepted settings past the contract limit, as (excess, a, b, row)."""
    half = 2 ** (k + 2)
    for a in QUERIES:
        for w in exponents:
            for root in oracle.roots(F(a) / 4, F(w)):
                if abs(root) >= 1:
                    continue
                b = text(root * half, 18)
                row = (1.0, *coded(a, b, k))
                if accepts(row):
                    # Past the limit both as stored codes and as the exact decimal setting.
                    excess = min(oracle.excess(row), oracle.excess((1, F(a) / 4, F(b) / half)))
                    if excess > 0:
                        yield excess, a, b, row


def scan(patterns="10"):
    """Wrong acceptances by k, with the production predictor and the public text path."""
    print("  k  condition      fits  gate  past limit by > 1e-12: fits settings (closer) | largest excess: any, gate passed"
          " | gate-passed settings accepted by equipment check and tolerance()")
    alone, needed, best = Counter(), Counter(), {}
    for k in range(2, 39, 3):
        c, conds, peak = Counter(), [], defaultdict(F)
        for i in range(int(patterns)):
            rows = pattern(i, 6 + 2 * (i % 2))
            result = fit(natural(rows, k))
            if isinstance(result, Refusal):
                c["refused"] += 1
                continue
            p, x = result.predictor, result.predictor.fit.x
            assert [[F(v) for v in r] for r in x.tolist()] == [
                [1, F(a, 4), F(2**k * a + e, 2 ** (k + 2))] for a, e in rows]
            oracle, passed = Oracle(x.tolist()), prediction_covariance_error_bound(p.fit) is not None
            conds.append(condition(x))

            def accepts(row, p=p):
                leverage = p.fit.prediction_leverage(np.array(row))
                return p.region.support(row[1:], leverage)["status"] in SUPPORTED

            found = list(search(p.fit, oracle, k, accepts, [2.0 ** (k - 57 + j / 2) for j in range(22)]))
            big = sum(f[0] > MATERIAL for f in found)
            c.update(fits=1, gate=passed, wrong=bool(big), settings=big, tiny=len(found) - big)
            for excess, a, b, row in found:
                assert by_text(p, a, b).status in SUPPORTED
                if excess > MATERIAL:
                    _, one, must = anatomy(p.fit, oracle, row)
                    alone[tuple(sorted(one))] += 1
                    needed[tuple(sorted(must))] += 1
                if passed:
                    center, box = equipment(p, a, b)
                    c["equipment"] += center["status"] == box["status"] == "pass"
                    c["gated"] += 1
                for key in ("any", "gate")[: 1 + passed]:
                    peak[key] = max(peak[key], excess)
                    if excess > best.get((k, key), (0,))[0]:
                        best[k, key] = excess, i, a, b
        span = f"{min(conds):.0e}-{max(conds):.0e}" if conds else "all refused"
        print(f"{k:3}  {span:12} {c['fits']:4} {c['gate']:5}   {c['wrong']:6} {c['settings']:8} ({c['tiny']}) | "
              f"{float(peak['any']):.2e} {float(peak['gate']):.2e} | {c['equipment']}/{c['gated']}",
              flush=True)
    print("errors that suffice alone:", dict(alone.most_common()))
    print("errors that are necessary:", dict(needed.most_common()))
    for (k, key), (excess, i, a, b) in best.items():
        print(f"  k={k} {key}: pattern {i} A={a} B={b} excess {float(excess):.3e}")


def large(patterns="4", *sizes):
    """Can the interval bound behind a tolerance box pass a setting past the contract limit?

    It passes when room = leverage_limit / (stored factor, exact sum) - 1 is at least pad, its own
    outward widening. A run repeated many times lowers h and pad but not the error of the first Q rows.
    """
    print("    n  fits gate-passed  largest room / pad  boxes passed past the limit (largest excess)")
    for copies in map(int, sizes or (1, 8, 64, 512)):
        c, ratio, worst, where = Counter(), 0.0, F(0), None
        for i in range(int(patterns)):
            base = pattern(i, 8)
            for k in (12, 16, 20, 22, 24):
                small = fit(natural(base, k)).predictor
                x = np.tile(small.fit.x, (copies, 1))
                ols = EffectsOLS(x, np.arange(len(x)) * 7.0 % 5, log_scale=False, test_level=0.05)
                c["fits"] += 1
                if prediction_covariance_error_bound(ols) is None:
                    continue
                c["gate"] += 1
                p = EffectsPredictor(small.design, ols, small.settings)
                surface, oracle = PredictionSurface(p, None), Oracle(small.fit.x.tolist(), copies)

                def accepts(row):
                    return surface.passes(None, tuple((v, v) for v in row[1:]))

                for a in QUERIES:
                    for root in oracle.roots(F(a) / 4, F(0)):
                        if abs(root) < 1:
                            row = np.array([1.0, float(F(a) / 4), float(root)])
                            low, high = _projections(np.column_stack((row, row)), ols.r_inv.T)
                            held = stored(ols, row.tolist())
                            pad = F(float(np.square(np.maximum(abs(low), abs(high))).sum())) / held - 1
                            ratio = max(ratio, float((F(p.region.leverage_limit) / held - 1) / pad))
                for excess, a, b, row in search(ols, oracle, k, accepts,
                                                [2.0 ** (k - 57 + j) for j in range(11)]):
                    c["passed"] += 1
                    if excess > worst:
                        worst, where = excess, (i, k, a, b)
        print(f"{8 * copies:5} {c['fits']:5} {c['gate']:11}  {ratio:18.3f}  {c['passed']:6}"
              f" ({float(worst):.2e}) {where or ''}", flush=True)


# Fixed cases: pattern, runs, k, A, B
CASES = {
    "small": (0, 6, 20, "-2.5", "-2621441.289692420592648498"),
    "gated": (21, 8, 23, "3", "25165822.080645148524673611"),  # Largest excess with the gate passed
    "ungated": (26, 6, 35, "-2.5", "-85899345921.637727687297310252"),  # One of the two largest
}


def cases(*names):
    for name, (i, n, k, a, b) in ((c, CASES[c]) for c in names or CASES):
        rows, half = pattern(i, n), 2 ** (k + 2)
        points = natural(rows, k)
        p = fit(points).predictor
        ols, x = p.fit, p.fit.x.tolist()
        oracle, bound = Oracle(x), prediction_covariance_error_bound(ols)

        def exact(value):
            return oracle.excess((1, F(a) / 4, F(value) / half))

        def shipped(value, q=p):
            return by_text(q, a, value).status in SUPPORTED

        row = (1.0, *coded(a, b, k))
        got, (e, one, must) = by_text(p, a, b), anatomy(ols, oracle, row)
        print(f"\n{name}: runs {points}\n  query A={a} B={b}: {got.status}, shipped h"
              f" {got.leverage!r}, shipped h_max {got.max_leverage!r}")
        print(f"  condition {condition(ols.x):.1e}, covariance bound"
              f" {'unavailable' if bound is None else f'{float(bound):.1e}'}")
        print(f"  exact h / (h_max (1 + 1e-9)) - 1: stored codes {float(oracle.excess(row)):.4e},"
              f" decimal setting {float(exact(b)):.4e}")
        assert abs(second(points, a, b) - exact(b)) < F(1, 10**60)
        assert got.status in SUPPORTED and oracle.excess(row) > 0 and exact(b) > 0
        print(f"  errors: {show(e)}; enough alone {sorted(one)}; necessary {sorted(must)}")

        for width in ("0", "0.000000000000000001", "0.000001", "0.01"):
            center, box = equipment(p, a, b, "0", width)
            print(f"  equipment check, B half width {width}: center {center['status']}"
                  f" ({center['reason']}), tolerance {box['status']}, {box['splits']} splits")

        kept = [t for d in range(19) for t in [text(F(b), d)] if exact(t) > 0 and shipped(t)]
        print(f"  shortest B text still accepted past the limit: {kept[0]}"
              f" (excess {float(exact(kept[0])):.2e}); {len(kept)} of 19 roundings")

        # Walk outward and inward one code at a time.
        out = 1 if exact(text(F(b) + F(b) / 2**40, 18)) > exact(b) else -1
        code, step, labels = row[2], Counter(), []
        for j in range(-400, 401):
            value = code + out * math.copysign(1, code) * j * math.ulp(code)
            t = text(F(value) * half, 18)
            assert coded(a, t, k)[1] == value
            past, ok = oracle.excess((1.0, row[1], value)) > 0, shipped(t)
            step[past, ok] += 1
            labels.append((past, ok))
        flips = sum(u != v for (_, u), (_, v) in zip(labels, labels[1:]))
        print(f"  801 neighboring B codes: past the limit {step[True, True]} accepted,"
              f" {step[True, False]} hidden; within it {step[False, True]} accepted,"
              f" {step[False, False]} hidden; shipped label changes {flips} times")

        far = 100 * max(abs(v - 1) for v in e.values())
        for w in (-far, far):
            root = min(oracle.roots(F(a) / 4, w), key=lambda r: abs(r - F(code)))
            t = text(root * half, 18)
            assert shipped(t) == (w < 0), "control mislabeled"
            print(f"  control at relative distance {float(w):+.1e}: {by_text(p, a, t).status}")

        orders, rng = Counter(), random.Random("orders")
        for _ in range(200):
            shuffled = rng.sample(points, n)
            q = fit(shuffled).predictor
            passed = prediction_covariance_error_bound(q.fit) is not None
            orders["gate passes" if passed else "gate withholds",
                   "accepted" if shipped(b, q) else "hidden"] += 1
        print(f"  same runs in 200 random orders: {dict(orders)}")


def box(i, n, copies, k, a, b):
    """Public tolerance check on a box of many distinct codes, every one past the contract limit."""
    i, n, copies, k = map(int, (i, n, copies, k))
    points, half = natural(pattern(i, n, copies), k), 2 ** (k + 2)
    start = time.process_time()
    p = fit(points).predictor
    ols, x = p.fit, p.fit.x.tolist()
    oracle, bound = Oracle(x), prediction_covariance_error_bound(ols)
    e, one, must = anatomy(ols, oracle, (1.0, *coded(a, b, k)))
    print(f"{len(points)} runs, pattern {i} repeated {copies} times, k={k}, production fit and gate"
          f" {time.process_time() - start:.1f} CPU s\n  runs {points[:n]}\n  A={a} B={b}:"
          f" {by_text(p, a, b).status}; covariance bound {float(bound):.1e}; {show(e)};"
          f" enough alone {sorted(one)}, necessary {sorted(must)}")
    y = F(a) / 4
    if len(points) <= 128:
        assert abs(second(points, a, b) - oracle.excess((1, y, F(b) / half))) < F(1, 10**60)
    vertex = sum(oracle.roots(y, F(0))) / 2
    for digits in range(12, 0, -1):
        width = D(1).scaleb(-digits)
        center, got = equipment(p, a, b, "0", f"{width:f}")
        low, high = F(b) - F(width), F(b) + F(width)
        ends = [oracle.excess((1, y, v / half)) for v in (low, high)]
        # h is convex in B, so with its minimum outside the box the least excess is at an end.
        least = min(ends) if not low <= vertex * half <= high else F(-1)
        codes = [coded(a, text(v, 30), k)[1] for v in (low, high)]
        count = round((codes[1] - codes[0]) / math.ulp(codes[0])) + 1
        print(f"  B half width {width:f}: tolerance {got['status']}, {got['splits']} splits,"
              f" about {count} codes, least exact excess in the box {float(least):+.2e}")
        if got["status"] != "pass":
            break


def main(name, *args):
    start = time.process_time()
    {"cases": cases, "box": box, "scan": scan, "large": large}[name](*args)
    print(f"[{name}: {time.process_time() - start:.1f} CPU s]")


if __name__ == "__main__":
    main(*sys.argv[1:])
