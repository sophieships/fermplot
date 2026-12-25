"""Exact records of shipped least-squares fits, for the posterior fit bounds in Lean.

python fit_records.py                    run every check, print counters, exit 1 on failure
python fit_records.py --tokens [TEXT]    print the records whose name contains TEXT
python fit_records.py --controls         print the controls, each after "# name must fail: ..."

records()    dicts with name, X, U, y, b, q, epsilon. Every number is a Fraction.
controls()   (record, checks that must fail) pairs.
evaluate(r)  exact quantities; failures(r) names the violated checks.
tokens(r)    whitespace tokens; parse(text) inverts it.

With G = XᵀX, b* the exact optimum, a = 1 − ε, g = Xᵀ(y − Xb) and E = ‖Uᵀg‖²:
    epsilon   ‖UᵀGU − I‖∞ ≤ ε < 1
    rss       a (RSS(b) − RSS(b*)) ≤ E
    query     a² (q·(b − b*))² ≤ ‖Uᵀq‖² E
X and U are the binary64 matrices the shipped fit stores, read exactly, so U depends on the
machine's LAPACK. Names are fit/response/query, and the response part fixes y and b:
    centered  y is the response after the fit subtracted its origin, b = base + correction
    restored  y is the recorded response, b = base + correction + origin e₀, added exactly
    stored    y is the recorded response, b is the rounded fit.beta
A query ending in -exact is the rational row that the matching -binary64 row rounds. On the
log scale y is a binary64 logarithm; the rounding of ln is outside the bounds.
"""

import gzip
import json
import math
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path

import app
import numpy as np
from app.services.effects.fit import (
    EffectsOLS, Scale, StudyEffects, StudyEffectsDesign, StudyUnit, coded_value,
    fit_effects_design, fit_study_effects,
)
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from check_covariance import PM, inverse, mul, tr

FIXTURES = Path(app.__file__).resolve().parents[1] / "tests" / "fixtures"
LINEAR = {"Norris": 1, "Pontius": 2, "NoInt1": 1, "Longley": None, "Filip": 10, "Wampler4": 5}
TRANSLATED = ("E", "F", "H3", "J-three-blocks")
SHIFTS = (0, 2**20, -(2**20), 2**40)


# Exact arithmetic
def matrix(m) -> tuple:
    return tuple(vector(row) for row in m)


def vector(v) -> tuple:
    return tuple(map(F, v.tolist() if isinstance(v, np.ndarray) else v))


def dot(u, v) -> F:
    return sum((a * b for a, b in zip(u, v, strict=True) if a and b), F(0))


def act(m, v) -> list[F]:
    return [dot(row, v) for row in m]


def plus(u, v, scale=1) -> tuple:
    return tuple(a + scale * b for a, b in zip(u, v, strict=True))


@lru_cache(maxsize=4)
def gram(x: tuple) -> tuple:
    g = mul(tr(x), x)
    inv = inverse(g)
    assert all(dot(r, c) == (i == j) for i, r in enumerate(g) for j, c in enumerate(tr(inv)))
    return g, inv


@lru_cache(maxsize=4)
def epsilon(x: tuple, u: tuple) -> F:
    m = mul(tr(u), mul(gram(x)[0], u))
    return max(sum((abs(v - (i == j)) for j, v in enumerate(r)), F(0)) for i, r in enumerate(m))


@lru_cache(maxsize=8)
def optimum(x: tuple, y: tuple) -> tuple:
    """The exact minimizer and its RSS, certified by the normal equations."""
    best = act(gram(x)[1], act(tr(x), y))
    residual = plus(y, act(x, best), -1)
    assert not any(act(tr(x), residual))
    return best, dot(residual, residual)


def evaluate(r: dict) -> dict:
    x, u, y, b, q = (r[k] for k in "XUybq")
    best, minimum = optimum(x, y)
    residual = plus(y, act(x, b), -1)
    rss, projected = dot(residual, residual), act(tr(u), act(tr(x), residual))
    row = act(tr(u), q)
    return {
        "best": best, "minimum": minimum, "rss": rss, "excess": rss - minimum,
        "E": dot(projected, projected), "leverage": dot(row, row),
        "difference": dot(q, plus(b, best, -1)), "epsilon": epsilon(x, u),
    }


def failures(r: dict) -> set[str]:
    """Decide the three checks from the record alone."""
    v, a = evaluate(r), 1 - r["epsilon"]
    ok = {
        "epsilon": v["epsilon"] <= r["epsilon"] < 1,
        "rss": a * v["excess"] <= v["E"],
        "query": a**2 * v["difference"] ** 2 <= v["leverage"] * v["E"],
    }
    return {name for name, passed in ok.items() if not passed}


# Shipped fits
def reference(name: str, change=lambda v: v):
    """Fit a shipped reference study with its default model."""
    path = FIXTURES / "effects_reference" / f"{name}.json"
    inputs = json.loads(path.read_text())["inputs"]
    names = [f["name"] for f in inputs["factors"]]
    units = [
        StudyUnit(
            row["id"], row["block"], dict(zip(names, row["levels"], strict=True)),
            [None if row["response"] is None else change(row["response"])], True,
        )
        for row in inputs["units"]
    ]
    numeric = [f["name"] for f in inputs["factors"] if f["kind"] == "numeric"]
    return fit_study_effects(units, names, Scale(inputs.get("scale", "raw")),
                             declared_numeric=numeric, test_level=0.05, power=0.8)


def mixed_blocked(scale: Scale, *, additive: bool = False):
    """Additive blocks, unequal numeric spacing and a three-level category, unbalanced."""
    values = [9.31, 10.72, 12.05, 8.87, 11.4, 12.9, 10.15, 9.02, 13.33, 9.94, 11.18]
    values += [12.41, 8.65, 10.09, 13.72, 9.57, 12.24, 11.06, 10.83, 9.48]
    units = []
    for i, value in enumerate(values):
        t, ph = ("30", "33.7", "41.3")[i // 3 % 3], ("6.4", "7.1")[i * i % 5 % 2]
        s = (i + i // 7) % 3
        if additive:  # an exact fit until the decimals become binary64
            value = float(Decimal(t) / 10 + Decimal(ph) + Decimal(3 * s + 2 * (i % 3)) / 10)
        units.append(StudyUnit(
            f"u{i:02}", f"day{i % 3 + 1}", {"T": t, "strain": "abc"[s], "pH": ph}, [value], True))
    # The default coding would treat the three temperatures as categories.
    design = StudyEffectsDesign(
        units, ["T", "strain", "pH"], "main_effects", numeric_factors=["T", "pH"])
    return fit_effects_design(
        design, [unit.responses for unit in design.units], scale, test_level=0.05, power=0.8,
        max_cells=None, declared_numeric=["T", "pH"])


def linear(name: str) -> tuple[EffectsOLS, tuple]:
    """Fit a NIST data set, with columns scaled by powers of two."""
    with gzip.open(FIXTURES / "nist_strd" / "lls" / f"{name}.dat.gz", "rt") as file:
        lines = file.read().rpartition("\nData:")[2].splitlines()[1:]
    y, *columns = np.array([line.split() for line in lines if line.strip()], dtype=float).T
    if (degree := LINEAR[name]) is None:
        x = np.column_stack((np.ones_like(y), *columns))
    else:
        x = np.vander(columns[0], degree + 1, increasing=True)[:, int(name == "NoInt1") :]
    x = x / np.exp2(np.frexp(np.abs(x).max(axis=0))[1] - 1)
    return EffectsOLS(x, y, log_scale=False, test_level=0.05), vector(y)


def dyadic(shift: int):
    return lambda v: round(v * 1024) / 1024 + shift


@lru_cache(maxsize=1)
def fits() -> tuple[list, list[str]]:
    """Return [(name, fit, recorded responses, queries)] and the studies without an OLS fit."""
    studies = [(p.stem, reference(p.stem)) for p in
               sorted((FIXTURES / "effects_reference").glob("*.json"))]
    studies += [(f"mixed-blocked-{s}", mixed_blocked(s)) for s in Scale]
    studies.append(("mixed-blocked-additive", mixed_blocked(Scale.RAW, additive=True)))
    studies += [(f"{n}-shift{c:+}", reference(n, dyadic(c))) for n in TRANSLATED for c in SHIFTS]
    out, refused = [], []
    for name, result in studies:
        if not isinstance(result, StudyEffects):
            refused.append(f"{name}:{type(result).__name__}")
            continue
        predictor = result.predictor
        recorded = vector([unit.response for unit in result.units])
        out.append((name, predictor.fit, recorded, study_queries(predictor)))
    for name in LINEAR:
        fit, recorded = linear(name)
        mean = tuple(sum(c) / len(c) for c in tr(matrix(fit.x)))
        last = np.eye(fit.x.shape[1])[-1]
        out.append((name, fit, recorded, pairs(vector(fit.x[0]), last, {
            "mean": (np.array(list(map(float, mean))), mean)})))
    return out, refused


# Queries
def exact_row(design, fixed: dict) -> tuple:
    """EffectsDesign.row in rationals, with exact codes and averages."""
    def basis(v: int, power: int = 1) -> list[F]:
        levels = design.variables[v]
        if v in design.codes:
            coding = design.coding[design.factor(v)]
            points = [fixed[v]] if v in fixed else levels
            codes = [(F(p) - F(coding.center)) / F(coding.half_range) for p in points]
            return [sum(c**power for c in codes) / len(codes)]
        if v not in fixed:
            return [F(1, len(levels))] * (len(levels) - 1)
        return [F(fixed[v] == level) for level in levels[1:]]

    row = [F(1)]
    for term in design.terms:
        if len(term) == 2 and term[0] == term[1]:
            row += basis(term[0], 2)
        else:
            columns = [F(1)]
            for v in term:
                columns = [c * d for c in columns for d in basis(v)]
            row += columns
    return tuple(row)


def binary64_row(design, fixed: dict) -> np.ndarray:
    coding = design.coding
    return design.row({
        v: coded_value(coding[design.factor(v)], p) if isinstance(p, Decimal) else p
        for v, p in fixed.items()
    })


def study_queries(predictor) -> dict:
    design = predictor.design
    first = design.offset
    low, high = ({first: design.variables[first][i]} for i in (0, -1))
    interior = {}
    for v in range(first, len(design.variables)):
        if v in design.codes:
            a, b = predictor.physical_bounds(v - first)
            interior[v] = a + (b - a) * Decimal("0.3")
        else:
            interior[v] = design.variables[v][-1]
    contrast = design.row(high) - design.row(low)
    return pairs(vector(predictor.fit.x[0]), contrast, {
        name: (binary64_row(design, fixed), exact_row(design, fixed))
        for name, fixed in (("average", {}), ("interior", interior))
    })


def pairs(tested, effect, both: dict) -> dict:
    out = {"tested": tested, "effect": vector(effect)}
    for name, (rounded, exact) in both.items():
        out[f"{name}-binary64"] = near = vector(rounded)
        assert all(abs(a - b) <= F(1, 2**48) for a, b in zip(near, exact, strict=True))
        if exact != near:
            out[f"{name}-exact"] = exact
    return out


# Records
def responses(fit: EffectsOLS, recorded: tuple) -> dict:
    base = plus(vector(fit._base), vector(fit._correction))
    origin = (F(fit.origin),) + (F(0),) * (len(base) - 1)
    return {
        "centered": (vector(fit.y), base),
        "restored": (recorded, plus(base, origin)),
        "stored": (recorded, vector(fit.beta)),
    }


def sharp(v: float) -> dict:
    """U = v I on XᵀX = 16 I, with q = G(b − b*): for 16v² ≤ 1 both bounds are equalities."""
    x, y = matrix(PM), tuple(F(i * i % 11) for i in range(16))
    u = matrix(v * np.eye(4))
    delta = (F(1), F(-2), F(1, 3), F(5))
    return {"name": f"sharp/{v.hex()}", "X": x, "U": u, "y": y,
            "b": plus(optimum(x, y)[0], delta), "q": tuple(16 * d for d in delta),
            "epsilon": abs(16 * F(v) ** 2 - 1)}


def records():
    """Yield records that satisfy every check."""
    for name, fit, recorded, queries in fits()[0]:
        x, u = matrix(fit.x), matrix(fit.r_inv)
        for kind, (y, b) in responses(fit, recorded).items():
            for query, q in queries.items():
                yield {"name": f"{name}/{kind}/{query}", "X": x, "U": u, "y": y, "b": b, "q": q,
                       "epsilon": epsilon(x, u)}
    for v in (0.25, 0.25 * (1 - 2**-20), 0.25 * (1 + 2**-20), 0.125):
        yield sharp(v)


def controls():
    """Yield (record, checks that must fail). Other checks may fail as well."""
    everything = {"epsilon", "rss", "query"}
    base = next(r for r in records() if r["name"] == "E/stored/average-binary64")
    x, u, eps = base["X"], base["U"], base["epsilon"]
    aligned = tuple(act(gram(x)[0], plus(base["b"], evaluate(base)["best"], -1)))

    def changed(name, must_fail, record=base, **fields):
        return {**record, **fields, "name": f"control/{name}"}, must_fail

    def times(m, i, j, factor):
        return tuple(tuple(v * factor if (r, c) == (i, j) else v for c, v in enumerate(row))
                     for r, row in enumerate(m))

    yield changed("epsilon-understated", {"epsilon"},
                  epsilon=F(eps.numerator - 1, eps.denominator))
    yield changed("factor-entry", {"epsilon"}, U=times(u, 0, 0, 1 + F(1, 2**30)))
    yield changed("factor-transposed", {"epsilon"}, U=tuple(zip(*u, strict=True)))
    yield changed("factor-rows-reversed", {"epsilon"}, U=u[::-1])
    yield changed("design-entry", {"epsilon"}, X=times(x, 0, 0, 1 + F(1, 2**20)))
    yield changed("factor-halved", everything, q=aligned,
                  U=tuple(tuple(v / 2 for v in row) for row in u))
    zero = tuple((F(0),) * len(u) for _ in u)
    yield changed("factor-zero", everything, q=aligned, U=zero)
    # ‖0 − I‖∞ = 1 ≤ 2, yet a² = 1: the query bound is false without ε < 1.
    yield changed("epsilon-above-one", {"epsilon", "query"}, q=aligned, U=zero, epsilon=F(2))
    low = sharp(0.25 * (1 - 2**-20))
    yield changed("sharp-epsilon-zero", everything, low, epsilon=F(0))
    yield changed("sharp-epsilon-understated", everything, low,
                  epsilon=low["epsilon"] * (1 - F(1, 2**60)))


def tokens(r: dict) -> str:
    """fit-bounds-v1 name n p, then X and U by rows, y, b, q and epsilon."""
    head = f"fit-bounds-v1 {r['name']} {len(r['X'])} {len(r['U'])}"
    rows = [*r["X"], *r["U"], r["y"], r["b"], r["q"], [r["epsilon"]]]
    return "\n".join([head, *(" ".join(map(str, row)) for row in rows)])


def parse(text: str) -> dict:
    mode, name, n, p, *rest = text.split()
    n, p, numbers = int(n), int(p), iter(map(F, rest))
    assert mode == "fit-bounds-v1" and len(rest) == n * p + p * p + n + 2 * p + 1

    def take(k):
        return tuple(next(numbers) for _ in range(k))

    return {"name": name, "X": tuple(take(p) for _ in range(n)),
            "U": tuple(take(p) for _ in range(p)), "y": take(n), "b": take(p), "q": take(p),
            "epsilon": take(1)[0]}


# Checks
def check_fits() -> None:
    ols, refused = fits()
    bound, rss, worst, moved = Counter(), Counter(), (0.0, ""), 0
    for name, fit, recorded, _ in ols:
        exact = epsilon(matrix(fit.x), matrix(fit.r_inv))
        shipped = prediction_covariance_error_bound(fit)
        assert shipped is None or shipped == exact, name
        bound["certified" if shipped is not None else f"withheld({name} {float(exact):.1e})"] += 1
        y = vector(fit.y)
        minimum = optimum(matrix(fit.x), y)[1]
        stored = F(fit.rss)
        rss["zero, exact positive" if not stored and minimum else "equal" if stored == minimum
            else "below" if stored < minimum else "above"] += 1
        if stored and minimum:
            worst = max(worst, (float(abs(stored / minimum - 1)), name))
        moved += any(plus(plus(y, recorded, -1), (F(fit.origin),) * len(y)))
    print(f"fits: {len(ols)}; without an OLS fit: {', '.join(refused) or 'none'}")
    print(f"shipped epsilon bound: {dict(bound)}; certified values equal the exact ones")
    print(f"shipped RSS against the exact minimum: {dict(rss)}; worst nonzero {worst}")
    print(f"fits where centered response plus origin differs from recorded: {moved}")


def check_records() -> None:
    seen, kinds, sizes, equal, previous = set(), Counter(), set(), 0, {}
    zero, rounding, wide = Counter(), (0.0, ""), Counter()
    for r in records():
        name, v, a = r["name"], evaluate(r), 1 - r["epsilon"]
        assert name not in seen and not failures(r), (name, failures(r))
        seen.add(name)
        parts = name.split("/")
        kinds[parts[1] if len(parts) == 3 else "sharp"] += 1
        sizes.add((len(r["X"]), len(r["U"])))
        wide[parts[0]] += r["epsilon"] > F(1, 10**8)
        delta = plus(r["b"], v["best"], -1)
        assert v["excess"] == dot(delta, act(gram(r["X"])[0], delta)) >= 0, name
        assert v["E"] <= (1 + r["epsilon"]) * v["excess"], name  # so E is never loose
        zero["excess"] += not v["excess"]
        zero["difference"] += not v["difference"]
        if len(parts) == 3:
            if parts[2].endswith("-exact"):
                gap = abs(dot(plus(r["q"], previous["q"], -1), r["b"]))
                rounding = max(rounding, (float(gap), name))
        elif r["epsilon"] == 1 - 16 * r["U"][0][0] ** 2:
            assert a * v["excess"] == v["E"]
            assert (a * v["difference"]) ** 2 == v["leverage"] * v["E"]
            equal += 1
        assert parse(tokens(r)) == r, name
        previous = r
    assert equal == 3
    print(f"records: {len(seen)} {dict(kinds)}, all three checks hold in all")
    widths = sorted({p for _, p in sizes})
    print(f"sizes: {len(sizes)} (n, p) pairs, p in {widths}; equality in {equal} sharp records")
    print(f"zero values: {dict(zero)}; records with epsilon above 1e-8: {dict(+wide)}")
    print(f"largest |(q_binary64 − q_exact)·b|: {rounding}")


def check_controls() -> None:
    for r, must_fail in controls():
        failed = failures(r)
        assert must_fail <= failed, (r["name"], failed)
        print(f"  {r['name']}: fails {', '.join(sorted(failed))}")


def check_origin() -> None:
    omitted, stale = math.inf, 0
    by_name = {}
    for name, fit, recorded, queries in fits()[0]:
        x, u, q = matrix(fit.x), matrix(fit.r_inv), queries["effect"]
        kinds = responses(fit, recorded)

        def value(y, b, x=x, u=u, q=q):
            v = evaluate({"X": x, "U": u, "y": y, "b": b, "q": q})
            return v["E"], v["excess"], v["difference"]

        y, b = kinds["centered"]
        base = value(y, b)
        by_name[name] = (y, b, base[0], value(*kinds["stored"])[0])
        move = tuple(F(i + 1, 3) * (-1) ** i for i in range(len(b)))
        assert value(plus(y, act(x, move)), plus(b, move)) == base, name
        if fit.origin and all(row[0] == 1 for row in x):
            wrong = value(y, kinds["stored"][1])  # centered response, uncentered beta
            assert wrong[1] >= F(fit.origin) ** 2, name
            omitted = min(omitted, float(wrong[0]) / fit.origin**2 / len(x))
        a, step = 1 - epsilon(x, u), F(max(map(abs, b))) / 2**20 or F(1)
        unit = (step,) + (F(0),) * (len(b) - 1)
        for case in ((y, plus(b, unit)), (plus(y, act(x, unit)), b)):
            assert a * value(*case)[1] > base[0], name
            stale += 1
    print(f"exact translation keeps E, excess and difference: {len(by_name)} fits")
    print(f"origin left out of y but kept in beta: E ≥ {omitted:.3f} n origin²")
    print(f"old E rejected after a 2⁻²⁰ relative change to b or y: {stale}")
    for name in TRANSLATED:
        rows = [by_name[f"{name}-shift{c:+}"] for c in SHIFTS]
        assert rows[0][:3] == rows[1][:3] == rows[3][:3], name  # same centered fit
        text = ", ".join(f"{c:+}: {math.sqrt(r[3]):.1e}" for c, r in zip(SHIFTS, rows, strict=True))
        print(f"  {name} sqrt(E) centered {math.sqrt(rows[0][2]):.1e}; stored at shift {text}")


def main(arguments: list[str]) -> None:
    if arguments[:1] == ["--tokens"]:
        for r in records():
            if "".join(arguments[1:]) in r["name"]:
                print(tokens(r))
    elif arguments == ["--controls"]:
        for r, must_fail in controls():
            print(f"# {r['name']} must fail: {' '.join(sorted(must_fail))}\n{tokens(r)}")
    elif arguments:
        raise SystemExit(__doc__)
    else:
        check_fits()
        check_records()
        check_controls()
        check_origin()
        print("all assertions passed")


if __name__ == "__main__":
    main(sys.argv[1:])
