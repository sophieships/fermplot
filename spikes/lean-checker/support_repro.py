"""Reproduce, isolate, count and repair runs that support() labels hidden_extrapolation.

python support_repro.py [section ...]    run cases, callers, controls, incidence, untested
python support_repro.py --cases          fit only the fixed cases (compare OPENBLAS_CORETYPE)
Exit 1 on failure.

Claim under test. The contract calls a row hidden extrapolation when h(x) > h_max (1 + 10⁻⁹),
with h(x) = x (XᵀX)⁻¹ xᵀ and h_max the largest h over the fitted runs. A fitted run has
h <= h_max, so it can never meet that definition. Shipped h comes from the inverse QR factor
and shipped h_max from the rows of Q, with different rounding errors.

Incidence family, fixed before its first run. Every fitted run is queried in natural units.
  pair      main effects, two factors, default coding. A uniform on 0..9, B = 10^k A + e with e
            uniform on 0..9. Runs n in {4, 6, 8, 12}, k = 2..9, seeds 1224..1227, 25 designs each.
  quad      full quadratic, one factor with authored number coding. Levels 0, 1, 10^k, every
            replicate count in {1, 2, 3}³ with a residual degree of freedom, k = 2..9.
  spread    as pair, with A and B independent and uniform on 0..99. 100 designs per n.
  standard  seven factorial and response-surface designs in ordinary units, three run orders.
Untested points, on pair designs whose covariance check passes: 12 random directions from the
centroid, scaled so that h / h_max - 1 is near each value in OFFSETS.
"""

import random
import sys
import time
from collections import Counter, defaultdict
from fractions import Fraction as F
from functools import cached_property, partial
from itertools import permutations, product
from uuid import UUID

import numpy as np
from app.schemas.study_effects import ResponseEffects
from app.services.effects.fit import (
    Refusal, Scale, StudyEffectsDesign, StudyUnit, check_equipment_setting, fit_effects_design,
    fit_study_effects, fitted_grid, named_prediction,
)
from app.services.effects.fit import predictions
from app.services.effects.fit.optimum import ResponseObjective, search_optima
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from app.services.effects.fit.predictions import FittedRegion
from app.services.exact_design import adjugate, integer_rows

LIMIT = 1 + F(1, 10**9)
HIDDEN = "hidden_extrapolation"
OFFSETS = (-1e-6, -1e-7, -1e-8, -3e-9, 5e-9, 1e-8, 1e-7, 1e-6)
RESPONSE = ResponseEffects.model_construct(response_id=UUID(int=1), inputs_digest="0" * 64)


# Shipped computation
def fit(points, model="main_effects", number=False, blocks=None):
    predictions.FittedRegion = FittedRegion  # Undo install() for each new fit.
    names = "ABCDEF"[: len(points[0])]
    units = [
        StudyUnit(f"{i:03d}", blocks and blocks[i], dict(zip(names, p)), [float(i * 7 % 5)], True)
        for i, p in enumerate(points)
    ]
    settings = {"test_level": 0.05, "power": 0.8, "declared_numeric": names}
    if not number:
        return fit_study_effects(units, names, Scale.RAW, model=model, **settings)
    design = StudyEffectsDesign(units, names, model, numeric_factors=names)
    values = [u.responses for u in design.units]
    return fit_effects_design(design, values, Scale.RAW, max_cells=None, **settings)


def by_natural(predictor, point):
    """Query with decimal text in planned units."""
    ids = {n: UUID(int=9 + i) for i, n in enumerate(predictor.design.factors)}
    setting = [f"{ids[n]}:{v}" for n, v in zip(ids, point)]
    return named_prediction(RESPONSE, predictor, None, ids, setting, None).prediction.support


def status(predictor, values):
    return predictor.predict(dict(zip(predictor.design.factors, values)))["support"]["status"]


# Rational oracle, using no shipped arithmetic
class Oracle:
    def __init__(self, x):
        rows = [[F(v) for v in r] for r in x.tolist()]
        p = range(len(rows[0]))
        self.gram = [[sum(r[i] * r[j] for r in rows) for j in p] for i in p]
        self.h = [self.leverage(r) for r in rows]
        self.top = max(self.h)

    def leverage(self, row):
        row = [F(v) for v in row]
        a = [g + [v] for g, v in zip(self.gram, row)]
        for i in range(len(a)):
            k = next(r for r in range(i, len(a)) if a[r][i])
            a[i], a[k] = a[k], a[i]
            a[i] = [v / a[i][i] for v in a[i]]
            for r in range(len(a)):
                if r != i and a[r][i]:
                    a[r] = [v - a[r][i] * w for v, w in zip(a[r], a[i])]
        return sum(v * r[-1] for v, r in zip(row, a))

    def hidden(self, row):
        return self.leverage(row) > self.top * LIMIT


def stored(fit_, row):
    """Leverage from the stored factor, summed exactly."""
    u = [[F(v) for v in r] for r in fit_.r_inv.tolist()]
    return sum(sum(F(a) * b[j] for a, b in zip(row.tolist(), u)) ** 2 for j in range(len(u)))


def anatomy(fit_, i, oracle):
    """Split shipped h / h_max into exact ratios, then apply one error at a time."""
    row, h, top = fit_.x[i], oracle.h[i], oracle.top
    query, held = F(fit_.prediction_leverage(row)), stored(fit_, row)
    q = F(float(fit_.leverage.max()))
    ratios = {"h / h_max, exact": h / top, "stored factor": held / h,
              "query rounding": query / held, "h_max from Q": top / q}
    alone = {"stored factor": held > top * LIMIT, "query rounding": h * query / held > top * LIMIT,
             "whole query": query > top * LIMIT, "h_max from Q": h > q * LIMIT}
    return ratios, alone


# Remedies
class Region(FittedRegion):
    """same: h_max from the query's evaluator. member: never label a fitted model row.
    exact: decide in integers and report correctly rounded leverages."""

    def __init__(self, design, fit, settings, *, rule):
        super().__init__(design, fit, settings)
        self.fit, self.rule = fit, rule
        if rule == "same":
            self.max_leverage = max(map(fit.prediction_leverage, fit.x))
            self.leverage_limit = self.max_leverage * (1 + 1e-9)

    def contains(self, numeric, leverage):
        # Blocks and categories need the model row, which callers do not pass.
        if self.rule == "same" or self.design.blocked or self.design.categorical:
            return super().contains(numeric, leverage)
        return self.support(numeric, leverage)["status"] in ("tested", "untested")

    @cached_property
    def integers(self):
        design, scale = integer_rows(self.fit.x)
        if design.shape[1] * max(abs(design).flat).bit_length() > 4096:
            return None  # Covariance check budget. Fall back to 'member'.
        inverse = adjugate(design.T @ design)
        if inverse is None:
            return None
        return inverse, scale, max(r @ inverse[0] @ r for r in design)

    def support(self, point, leverage, *, block=None):
        fixed = dict(enumerate(point, start=self.design.offset))
        if self.design.blocked and block is not None:
            fixed[0] = block
        row = self.design.row(fixed)
        if self.rule == "same":
            return super().support(point, leverage, block=block)
        if self.rule == "exact" and self.integers is not None:
            (inverse, det), scale, top = self.integers
            v, d = integer_rows(row[None])
            value = scale**2 * (v[0] @ inverse @ v[0])  # h = value / (d² det), h_max = top / det
            hidden = value * 10**9 > d**2 * top * (10**9 + 1)
            leverage, maximum = float(F(value, d**2 * det)), float(F(top, det))
        else:
            member = bool((self.fit.x == row).all(axis=1).any())
            hidden, maximum = leverage > self.leverage_limit and not member, self.max_leverage
        result = super().support(point, 0.0, block=block)
        result |= {"leverage": leverage, "max_leverage": maximum}
        if hidden and result["status"] != "outside_range":
            result["status"] = HIDDEN
            result.pop("message", None)
        return result


RULES = ("shipped", "same", "member", "exact")
REGIONS = {r: partial(Region, rule=r) for r in RULES[1:]} | {"shipped": FittedRegion}


def install(p, rule):
    """Swap the region class for every caller until the next fit()."""
    predictions.FittedRegion = REGIONS[rule]
    kept = p.__dict__.setdefault("kept", {})
    p.__dict__["region"] = kept.get(rule) or kept.setdefault(
        rule, REGIONS[rule](p.design, p.fit, p.settings))


# Points, model, authored number coding, and the run under test
CASES = {
    "4 runs, one factor": ([("0",), ("1",), ("1",), ("10000000",)], "full_quadratic", True, 0),
    "4 runs, exact codes": ([("0",), ("1",), ("1",), (str(2**25),)], "full_quadratic", True, 0),
    "4 runs, default coding": (
        [("0", "1"), ("0", "2"), ("3", "3000000"), ("1", "1000001")], "main_effects", False, 0),
    "6 runs, as reported": (
        [("2", "19999998"), ("5", "50000003"), ("7", "70000001"), ("0", "4"), ("0", "0"),
         ("5", "50000000")], "main_effects", False, 3),
}


def check_cases(brief=False):
    for name, (points, model, number, i) in CASES.items():
        result = fit(points, model, number)
        p, x = result.predictor, result.predictor.fit.x
        coded = [p.design.codes[a][v] for a, v in enumerate(points[i])]
        natural = by_natural(p, points[i])
        labels = {status(p, points[i]), status(p, coded), natural.status}
        assert len(labels) == 1 and type(p.region) is FittedRegion
        if brief:
            print(f"{name}: {natural.status}, h / h_max - 1 = "
                  f"{natural.leverage / natural.max_leverage - 1:+.2e}")
            continue
        oracle = Oracle(x)
        lost = [k for k, q in enumerate(points) if by_natural(p, q).status == HIDDEN]
        bound = prediction_covariance_error_bound(p.fit)
        cond = np.linalg.cond(x / np.linalg.norm(x, axis=0))
        axes = [[F(v) for v in axis] for axis in zip(*points)]
        exact = all(F(c) == (2 * v - min(a) - max(a)) / (max(a) - min(a))
                    for j, a in enumerate(axes, 1) for c, v in zip(x[:, j].tolist(), a))
        ratios, alone = anatomy(p.fit, i, oracle)
        print(f"\n{name}: run {i} {points[i]} is {natural.status} by text, code and natural units")
        print(f"  mislabeled runs {lost}; exact h {float(oracle.h[i]):.9f}, exact h_max"
              f" {float(oracle.top):.9f}; codes {'exact' if exact else 'rounded'};"
              f" scaled condition {cond:.1e}; epsilon {bound and f'{float(bound):.1e}'}")
        print("  " + "; ".join(f"{k} {float(v - 1):+.2e}" for k, v in ratios.items()),
              f"\n  enough alone: {[k for k, v in alone.items() if v]}\n  {natural.message}")
        assert not oracle.hidden(x[i])
        for rule in RULES[1:]:
            install(p, rule)
            assert all(by_natural(p, q).status == "tested" for q in points), (name, rule)


def check_callers():
    p = fit(*CASES["4 runs, one factor"][:3]).predictor
    for rule in RULES:
        install(p, rule)
        center = check_equipment_setting(p, [], {"A": "0"}, half_widths={"A": "0"})["center"]
        [best] = search_optima(p.design, p.fit, p.settings, model="full_quadratic",
                               objective=ResponseObjective.MINIMIZE).values()
        print(f"{rule}: at the run A = 0, equipment check {center['status']} ({center['reason']}),"
              f" grid estimate {fitted_grid(p).estimates[0]}; minimizing search returns"
              f" A = {best['natural']['A']} with mean {best['prediction']['estimate']:.6g}")
    install(p, "shipped")
    points = CASES["6 runs, as reported"][0]
    lost, values = defaultdict(Counter), defaultdict(set)
    for order in permutations(points):
        q = fit(list(order)).predictor
        for rule in ("shipped", "exact"):
            install(q, rule)
            found = [q.predict(dict(zip("AB", v)))["support"] for v in points]
            lost[rule][sum(v["status"] == HIDDEN for v in found)] += 1
            values[rule].add(tuple((v["leverage"], v["max_leverage"]) for v in found))
    for rule in lost:
        print(f"6 runs in all 720 orders, {rule}: fits by mislabeled runs"
              f" {dict(sorted(lost[rule].items()))}, {len(values[rule])} leverage sets")
    assert len(values["exact"]) == 1


def standard():
    def scaled(rows, count):
        ranges = [(F("7"), F("0.4")), (F("32.5"), F("4.5")), (F("6.75"), F("4.25"))]
        rows = [*rows, *[(0, 0, 0)] * count]
        return [tuple(str(float(m + h * F(v))) for v, (m, h) in zip(r, ranges)) for r in rows]

    two, three = (list(product((-1, 1), repeat=n)) for n in (2, 3))
    edges = [r for r in product((-1, 0, 1), repeat=3) if r.count(0) == 1]
    axial = [tuple(s * (j == i) for j in range(3)) for i in range(3) for s in (-1, 1)]
    star = [(s, 0) for s in ("1.41421356", "-1.41421356")]
    star += [r[::-1] for r in star]
    pair, square = "two_factor_interactions", "full_quadratic"

    def flat(rows, count):
        return [p[:2] for p in scaled(rows, count)]

    return {
        "2² + 3 centers": (flat(two, 3), pair),
        "2³ + 3 centers": (scaled(three, 3), pair),
        "2³ twice": (scaled(three * 2, 0), pair),
        "rotatable composite": (flat(two + star, 5), square),
        "face-centered composite": (scaled(three + axial, 4), square),
        "Box-Behnken": (scaled(edges, 3), square),
        "3²": (flat(product((-1, 0, 1), repeat=2), 0), square),
    }


def check_controls():
    for name, (points, model) in standard().items():
        p = fit(points, model, True).predictor
        assert type(p.region) is FittedRegion
        excess = max(by_natural(p, q).leverage for q in points) / p.region.max_leverage - 1
        assert all(by_natural(p, q).status == "tested" for q in points)
        print(f"{name}: all {len(points)} runs tested, largest h / h_max - 1 = {excess:+.1e}")
    # Real extrapolation must survive. A = 1 was run in block X only, so its block average is
    # not a fitted row: h = 1.375 against h_max = 1.
    box = fit(*standard()["Box-Behnken"], True).predictor
    blocked = fit([("0",), ("1",), ("0",), ("0",)], blocks="XXYY").predictor
    for rule in RULES:
        install(box, rule)
        install(blocked, rule)
        corner, average = box.predict(dict.fromkeys("ABC", 1.0)), blocked.evaluate({"A": "1"})
        assert corner["support"]["status"] == average.support["status"] == HIDDEN
        assert blocked.evaluate({"A": "1"}, block="X").support["status"] == "tested"
        assert box.predict({"A": 1.1, "B": 0.0, "C": 0.0})["support"]["status"] == "outside_range"
    print("Box-Behnken corner, block average, outside range: same label under every rule")


def pairs(k, n, count, rng, independent=False):
    for _ in range(count):
        a = [rng.randrange(100 if independent else 10) for _ in range(n)]
        b = [rng.randrange(100) if independent else 10**k * v + rng.randrange(10) for v in a]
        yield [(str(v), str(w)) for v, w in zip(a, b)]


def family():
    for k in range(2, 10):
        for n, seed in product((4, 6, 8, 12), range(1224, 1228)):
            for points in pairs(k, n, 25, random.Random(f"{seed}/{k}/{n}")):
                yield "pair", k, seed, points, "main_effects", False
        for r in product((1, 2, 3), repeat=3):
            if sum(r) > 3:
                points = [(str(v),) for v, m in zip((0, 1, 10**k), r) for _ in range(m)]
                yield "quad", k, 0, points, "full_quadratic", True
    for n in (4, 6, 8, 12):
        for points in pairs(0, n, 100, random.Random(f"spread/{n}"), True):
            yield "spread", 0, 0, points, "main_effects", False
    for points, model in standard().values():
        for order in range(3):
            shuffled = random.Random(order).sample(points, len(points))
            yield "standard", 0, 0, shuffled, model, True


def check_incidence():
    cells, causes, seeds = defaultdict(Counter), Counter(), defaultdict(Counter)
    conds, remaining = [], Counter()
    for name, k, seed, points, model, number in family():
        cell, result = cells[name, k], fit(points, model, number)
        if isinstance(result, Refusal):
            cell["refused"] += 1
            continue
        p = result.predictor
        found = {q: by_natural(p, q).status for q in set(points)}
        labels = [found[q] for q in points]
        assert set(labels) <= {"tested", HIDDEN}
        lost = [i for i, s in enumerate(labels) if s == HIDDEN]
        passed = prediction_covariance_error_bound(p.fit) is not None
        hit = bool(lost)
        cell.update(designs=1, runs=len(points), lost=len(lost), hit=hit, passed=passed,
                    both=passed and hit)
        seeds[name, k, seed].update(designs=1, hit=hit)
        for rule in RULES[1:]:
            install(p, rule)
            remaining[rule] += sum(by_natural(p, q).status != "tested" for q in set(points))
        install(p, "shipped")
        if lost:
            x = p.fit.x
            conds.append(np.linalg.cond(x / np.linalg.norm(x, axis=0)))
            oracle = Oracle(x)
            for i in lost:
                assert not oracle.hidden(x[i])
                alone = anatomy(p.fit, i, oracle)[1]
                causes[alone["h_max from Q"], alone["whole query"]] += 1
    print("family    k  refused  fitted  designs hit  (by seed)   runs hit     hit | check passes")
    for (name, k), c in cells.items():
        rates = [100 * s["hit"] / s["designs"] for key, s in seeds.items() if key[:2] == (name, k)]
        print(f"{name:8} {k:2} {c['refused']:8} {c['designs']:7} {c['hit']:5} {c['hit'] / c['designs']:6.1%}"
              f"  {min(rates):3.0f}-{max(rates):.0f}%  {c['lost']:5}/{c['runs']:<5}"
              f"  {c['both']:4}/{c['passed']}")
    print(f"smallest scaled condition number among hit designs: {min(conds):.1e}")
    print("mislabeled runs by error enough alone (h_max from Q, whole query):", dict(causes))
    print("mislabeled settings left:", {r: remaining[r] for r in RULES[1:]})
    assert not any(remaining.values())


def check_untested():
    wrong, total, directions = defaultdict(Counter), Counter(), random.Random(1224)
    for k, n in product((3, 5, 6, 7), (4, 6, 8, 12)):
        for points in pairs(k, n, 10, random.Random(f"untested/{k}/{n}")):
            result = fit(points)
            if isinstance(result, Refusal):
                continue
            p = result.predictor
            if prediction_covariance_error_bound(p.fit) is None:
                continue
            oracle, middle = Oracle(p.fit.x), p.fit.x.mean(axis=0)
            for offset in (o for o in OFFSETS for _ in range(12)):
                step = np.array([0.0, directions.gauss(0, 1), directions.gauss(0, 1)])
                gain = oracle.leverage(middle + step) - oracle.leverage(middle)
                size = (oracle.top * F(1 + offset) - oracle.leverage(middle)) / gain
                row = middle + step * float(size) ** 0.5
                if abs(row[1:]).max() > 1:
                    continue
                truth = oracle.hidden([1.0, *row[1:]])
                total[k] += 1
                for rule in RULES:
                    install(p, rule)
                    label = status(p, map(float, row[1:])) == HIDDEN
                    wrong[k][rule, label] += label != truth
    print("untested points near the boundary, wrongly supported + wrongly hidden:")
    for k in total:
        print(f"  pair k = {k}, {total[k]} points: "
              + ", ".join(f"{r} {wrong[k][r, False]}+{wrong[k][r, True]}" for r in RULES))
    assert not any(w["exact", v] for w in wrong.values() for v in (False, True))


def main(names):
    for name in names or ("cases", "callers", "controls", "incidence", "untested"):
        start = time.perf_counter()
        print(f"\n== {name} ==")
        globals()[f"check_{name}"]()
        print(f"[{time.perf_counter() - start:.0f} s]")
    print("\nall assertions passed")


if __name__ == "__main__":
    check_cases(brief=True) if sys.argv[1:] == ["--cases"] else main(sys.argv[1:])
