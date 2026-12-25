"""Exact check of the shipped prediction_covariance_error_bound on synthetic matrices.

python check_covariance.py             run every check, print measurements, exit 1 on failure
python check_covariance.py --json      print fixtures() as JSON
python check_covariance.py --tokens    print every fixture as whitespace tokens (lean_text)

class Reference uses no shipped code. It reads each binary64 entry as
a Fraction and decides, by rational elimination on G⁻¹ = (XᵀX)⁻¹, whether
    (1 − t) G⁻¹ ⪯ UUᵀ ⪯ (1 + t) G⁻¹,
which holds exactly when |u UUᵀuᵀ / u G⁻¹uᵀ − 1| ≤ t for every nonzero row u.
"""

import json
import math
import sys
from fractions import Fraction as F

import numpy as np
from app.services.effects.fit import Scale, StudyUnit, fit_study_effects
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound

LIMIT = F(1, 10**8)
Q = list[list[F]]


# Rational reference
def exact(m) -> Q:
    return [[F(v) for v in row] for row in np.asarray(m, dtype=float).tolist()]


def tr(a: Q) -> Q:
    return [list(c) for c in zip(*a, strict=True)]


def mul(a: Q, b: Q) -> Q:
    columns = tr(b)
    return [[sum((x * y for x, y in zip(r, c, strict=True)), F(0)) for c in columns] for r in a]


def form(u: list[F], a: Q, v: list[F]) -> F:
    return mul(mul([u], a), tr([v]))[0][0]


def inverse(a: Q) -> Q:
    n = len(a)
    m = [row[:] + [F(i == j) for j in range(n)] for i, row in enumerate(a)]
    for i in range(n):
        k = next(r for r in range(i, n) if m[r][i])
        m[i], m[k] = m[k], m[i]
        m[i] = [v / m[i][i] for v in m[i]]
        for r in range(n):
            if r != i and m[r][i]:
                f = m[r][i]
                m[r] = [v - f * w for v, w in zip(m[r], m[i], strict=True)]
    return [row[n:] for row in m]


def psd(a: Q) -> bool:
    """Decide positive semidefiniteness of a symmetric matrix by exact elimination."""
    a = [row[:] for row in a]
    for i in range(len(a)):
        d = a[i][i]
        if d < 0 or (d == 0 and any(a[i][i + 1 :])):
            return False
        for r in range(i + 1, len(a)) if d else ():
            f = a[r][i] / d
            a[r] = [v - f * w for v, w in zip(a[r], a[i], strict=True)]
    return True


class Reference:
    def __init__(self, x, u):
        self.x, self.u = exact(x), exact(u)
        self.g = mul(tr(self.x), self.x)
        self.inv = inverse(self.g)
        self.cov = mul(self.u, tr(self.u))
        p = len(self.g)
        product = mul(tr(self.u), mul(self.g, self.u))
        self.m = [[product[i][j] - (i == j) for j in range(p)] for i in range(p)]
        self.epsilon = max(sum(map(abs, row), F(0)) for row in self.m)

    def holds(self, t: F) -> bool:
        """Is the relative leverage error at most t for every nonzero row?"""
        pairs = [list(zip(a, b, strict=True)) for a, b in zip(self.inv, self.cov, strict=True)]
        return psd([[(1 + t) * h - s for h, s in row] for row in pairs]) and psd(
            [[s - (1 - t) * h for h, s in row] for row in pairs]
        )

    def relative_error(self, row: list[F]) -> F:
        return form(row, self.cov, row) / form(row, self.inv, row) - 1

    def supremum(self, steps: int = 30) -> tuple[F, F]:
        """Bracket the largest relative leverage error over all rows."""
        low, high = F(0), self.epsilon
        if self.holds(low):
            return low, low
        for _ in range(steps):
            mid = (low + high) / 2
            low, high = (low, mid) if self.holds(mid) else (mid, high)
        return low, high

    def witness(self) -> list[F]:
        """A binary64 row whose relative error nearly attains the supremum.

        Power iteration in Python floats, so the row does not depend on LAPACK.
        """
        m = [[float(v / (self.epsilon or 1)) for v in r] for r in self.m]
        v, size = [1 / (i + 1) for i in range(len(m))], 0.0
        for _ in range(400 if self.epsilon else 0):
            w = [math.sumprod(r, v) for r in m]
            z = [math.sumprod(r, w) for r in m]
            size = max(map(abs, z)) / max(map(abs, v))
            v = [a / max(map(abs, z)) for a in z]
        w, root = [math.sumprod(r, v) for r in m], math.sqrt(size)
        # Mv ± √size v separates eigenvalues of equal magnitude and opposite sign.
        pair = [[a + sign * root * b for a, b in zip(w, v, strict=True)] for sign in (1, -1)]
        v = max(pair, key=lambda c: max(map(abs, c))) if size else v
        row = tr(mul(self.g, mul(self.u, [[F(a)] for a in v])))[0]
        if not any(row):  # U = 0 gives every row the same error, −1
            row[0] = F(1)
        largest = max(map(abs, row))
        return [F(float(r / largest)) for r in row]


def adjacent(build, good: float, bad: float) -> tuple[float, float]:
    """Neighboring binary64 values on either side of ε = 10⁻⁸, by the reference."""
    def ok(v):
        return Reference(*build(v)).epsilon <= LIMIT

    assert ok(good) and not ok(bad)
    while (mid := (good + bad) / 2) not in (good, bad):
        good, bad = (mid, bad) if ok(mid) else (good, mid)
    assert math.nextafter(good, bad) == bad
    return good, bad


# Fixtures
PM = np.array([[1.0, a, b, a * b] for a in (-1, 1) for b in (-1, 1)] * 4)  # XᵀX = 16 I
QUAD = np.array([[1.0, a, a * a] for a in (-1, -0.5, 0, 0.5, 1, 0.25)])
HADAMARD = np.array([[1.0, 1, 1, 1], [1, -1, 1, -1], [1, 1, -1, -1], [1, -1, -1, 1]])
# EffectsOLS(X).r_inv upper triangles for collinear(24) and collinear(25), captured once
# from LAPACK so that the fixtures do not depend on the machine that generates them.
FROZEN = {
    24: "-0x1.279a74590331dp-2 -0x0.0p+0 -0x1.6598a7d69f3ccp-33 "
    "0x1.8c97ef43f7248p-2 -0x1.35affed63864ep+22 0x1.35afff5218648p+22",
    25: "-0x1.279a74590331dp-2 -0x0.0p+0 -0x1.6598a7d12159dp-32 "
    "0x1.8c97ef43f7248p-2 -0x1.35afff0f66dc3p+23 0x1.35afff4d56dbfp+23",
}


def collinear(k: int) -> np.ndarray:
    a = np.tile([-1.0, -1 / 3, 1 / 3, 1.0], 3)
    w = np.array([1.0, -1, -1, 1, 1, 1, -1, -1, -1, 1, 1, -1])
    return np.column_stack((np.ones(12), a, a + 2.0**-k * w))


def upper(entries: str) -> np.ndarray:
    u = np.zeros((3, 3))
    u[np.triu_indices(3)] = [float.fromhex(v) for v in entries.split()]
    return u


def scaled(v):
    return PM, v * np.eye(4)


def shifted(target):
    """U with UᵀGU ≈ I + target, for G = 16 I and a symmetric target."""
    return PM, (np.eye(4) + np.triu(target, 1) + np.diag(np.diag(target)) / 2) / 4


def two_level(k: int):
    d = 2.0**-k
    x = np.array([[1.0, 1 - d], [1.0, 1 + d]] * 2)
    return x, np.array([[0.5, -(2.0 ** (k - 1))], [0.0, 2.0 ** (k - 1)]])


def cases():
    """Yield (id, X, U, shipped behavior, reason)."""
    ok, over = ("accept", "within_limit"), ("withhold", "epsilon_over_limit")
    yield "exact", *scaled(0.25), *ok
    for name, bad in (("high", 0.2501), ("low", 0.2499)):
        a, b = adjacent(scaled, 0.25, bad)
        yield f"scale_{name}_pass", *scaled(a), *ok
        yield f"scale_{name}_withheld", *scaled(b), *over
    ones = np.ones((4, 4))
    a, b = adjacent(lambda c: shifted(c * ones), 1e-9, 1e-8)
    yield "coupled_pass", *shifted(a * ones), *ok
    yield "coupled_withheld", *shifted(b * ones), *over
    yield "conservative_withheld", *shifted(4e-9 * HADAMARD), *over
    for k, verdict in ((24, ok), (25, over)):
        yield f"qr_collinear_{k}", collinear(k), upper(FROZEN[k]), *verdict
    u = upper(FROZEN[24])
    yield "column_signs_and_order", collinear(24), u[:, [2, 0, 1]] * [-1, 1, -1], *ok
    x, exact_u = two_level(3)
    yield "transposed_factor", x, exact_u.T, *over
    yield "factor_of_another_design", two_level(4)[0], exact_u, *over
    yield "forward_factor", x, np.array([[2.0, 2.0], [0.0, 0.25]]), *over
    yield "zero_factor", x, np.zeros((2, 2)), *over
    yield "rank_policy_pass", *two_level(38), *ok
    yield "rank_policy_withheld", *two_level(39), "withhold", "rank_policy"


def fixtures() -> list[dict]:
    """Exact data for a later checker. Every number is an "n/d" or "n" string.

    epsilon     exact ‖UᵀXᵀXU − I‖∞, present even when the shipped function withholds
    shipped     value the shipped function returns, or None
    reason      within_limit | epsilon_over_limit | rank_policy (a binary64 SVD rule that
                an exact ε checker does not model: there epsilon ≤ limit yet shipped is None)
    understated a claim one numerator unit below epsilon, which a checker must reject
    witness     row q with exact leverage h = q G⁻¹qᵀ and stored h = ‖qU‖²
    supremum    [low, high] around the largest |stored h / h − 1| over all rows
    """
    out = []
    for name, x, u, verdict, reason in cases():
        ref = Reference(x, u)
        eps, q = ref.epsilon, ref.witness()
        out.append(
            {
                "id": name,
                "n": len(x),
                "p": len(u),
                "X": [[str(v) for v in row] for row in ref.x],
                "U": [[str(v) for v in row] for row in ref.u],
                "epsilon": str(eps),
                "limit": str(LIMIT),
                "epsilon_within_limit": eps <= LIMIT,
                "shipped": str(eps) if verdict == "accept" else None,
                "expected": verdict,
                "reason": reason,
                "understated": str(F(eps.numerator - 1, eps.denominator)),
                "witness": {
                    "q": [str(v) for v in q],
                    "h": str(form(q, ref.inv, q)),
                    "stored_h": str(form(q, ref.cov, q)),
                },
                "supremum": [str(v) for v in ref.supremum()],
            }
        )
    return out


def lean_text(f: dict) -> str:
    """covariance-v1 id n p, then X by rows, U by rows, epsilon, limit, expected, reason."""
    rows = [" ".join(row) for row in f["X"] + f["U"]]
    head = f"covariance-v1 {f['id']} {f['n']} {f['p']}"
    return "\n".join([head, *rows, f"{f['epsilon']} {f['limit']}", f"{f['expected']} {f['reason']}"])


# Checks
def shipped(x, u=None):
    """Fit the shipped class, optionally replace its factor, and call the shipped check."""
    fit = fitted(x)
    if u is not None:
        fit.r_inv = u
    return fit, prediction_covariance_error_bound(fit)


def fitted(x):
    y = np.sin(np.arange(1.0, len(x) + 1))
    return EffectsOLS(x, y, log_scale=False, test_level=0.05)


def agrees(x, u, value) -> Reference:
    """The shipped value is ε or None by the exact limit, and ε encloses every row."""
    ref = Reference(x, u)
    assert value == (ref.epsilon if ref.epsilon <= LIMIT else None), (value, ref.epsilon)
    assert ref.holds(ref.epsilon)
    return ref


def check_fixtures() -> None:
    print("fixture                     epsilon        supremum       ratio  shipped")
    for (name, x, u, verdict, reason), f in zip(cases(), fixtures(), strict=True):
        value = shipped(x, u)[1]
        ref, eps = Reference(x, u), F(f["epsilon"])
        assert (None if value is None else str(value)) == f["shipped"], name
        assert (eps <= LIMIT) == (reason != "epsilon_over_limit"), name
        assert ref.holds(eps) and mul(ref.g, ref.inv) == exact(np.eye(len(u))), name
        low, high = map(F, f["supremum"])
        q = [F(v) for v in f["witness"]["q"]]
        seen = abs(ref.relative_error(q))
        # The witness is rounded to binary64, so it can sit just below the bracket.
        assert low * (1 - F(1, 10**4)) <= seen <= high <= eps, name
        assert eps * eps <= len(u) * high * high, name  # ‖M‖∞ ≤ √p ‖M‖₂
        ratio = float(eps / high) if high else 1.0
        print(f"{name:26} {float(eps):.8e} {float(high):.8e} {ratio:.3f}  {verdict} {reason}")
    # Closed forms, worked by hand from XᵀX = 16 I and U = vI.
    for v in (0.25, 0.2501, 0.0):
        assert Reference(*scaled(v)).epsilon == abs(16 * F(v) ** 2 - 1)
    # The largest entry of M is not a bound: for M = cJ the error reaches 4c.
    ref = Reference(*shifted(2e-9 * np.ones((4, 4))))
    entry = max(abs(v) for row in ref.m for v in row)
    assert not ref.holds(entry) and not ref.holds(3 * entry) and ref.holds(ref.epsilon)


def check_float_control() -> None:
    wrong = []
    for name, x, u, *_ in cases():
        naive = abs(u.T @ (x.T @ x) @ u - np.eye(len(u))).sum(axis=1).max()
        if (naive <= 1e-8) != (Reference(x, u).epsilon <= LIMIT):
            wrong.append(name)
    print(f"binary64 evaluation of the same formula misjudges: {', '.join(wrong) or 'none'}")


def designs(rng):
    """Honest full-rank designs over a range of sizes, column units and collinearity."""
    for p in (1, 2, 3, 5, 8):
        for k in (0, 8, 16, 22, 26, 30):
            x = np.column_stack((np.ones(p + 6), rng.uniform(-1, 1, (p + 6, p - 1))))
            if p > 2:
                x[:, 2] = x[:, 1] + 2.0**-k * x[:, 2]
                x[:, 1:] *= 10.0 ** rng.integers(-6, 7, p - 1)
            yield x


def check_honest_and_perturbed() -> None:
    rng = np.random.default_rng(1224)
    accepted, withheld, changed, rejected, ratios = [], [], 0, 0, []
    for x in designs(rng):
        fit, value = shipped(x)
        ref = agrees(x, fit.r_inv, value)
        (withheld if value is None else accepted).append(float(ref.epsilon))
        if ref.epsilon:
            ratios.append(float(ref.epsilon / abs(ref.relative_error(ref.witness()))))
        for _ in range(8):
            u, v = ([F(int(n)) for n in rng.integers(-9, 10, x.shape[1])] for _ in "uv")
            gap = form(u, ref.cov, v) - form(u, ref.inv, v)
            hh = form(u, ref.inv, u) * form(v, ref.inv, v)
            assert gap * gap <= ref.epsilon**2 * hh
        for k in (20, 27, 29, 40):
            for sign in (-1, 1):
                u = fit.r_inv.copy()
                i = int(rng.integers(len(u)))
                u[i, int(rng.integers(i, len(u)))] *= 1 + sign * 2.0**-k
                rejected += (result := shipped(x, u)[1]) is None
                agrees(x, u, result)
                changed += 1
    print(f"honest QR: {len(accepted)} accepted, epsilon {min(accepted):.1e} to {max(accepted):.1e};"
          f" {len(withheld)} withheld, {min(withheld):.1e} to {max(withheld):.1e}")
    print(f"perturbed factors: {changed} compared, {rejected} withheld, 0 disagreements")
    print(f"epsilon / attained error on honest fits: {min(ratios):.3f} to {max(ratios):.3f}")


def check_invariance_and_policy() -> None:
    x, u = collinear(24), upper(FROZEN[24])
    base = shipped(x, u)[1]
    d = np.array([1.0, 2.0**20, 2.0**-30])
    assert shipped(x * d, u / d[:, None])[1] == base  # column units
    assert shipped(x[::-1], u)[1] == base and shipped(np.asfortranarray(x), u)[1] == base
    assert shipped(x, -u[:, [1, 2, 0]])[1] == base  # UUᵀ is unchanged
    assert shipped(x, u[[1, 0, 2]])[1] is None  # UUᵀ is permuted
    assert shipped(QUAD, u)[1] is None
    good = shipped(QUAD)[0].r_inv
    assert shipped(QUAD, good)[1] is not None
    broken = good.copy()
    broken[0, 0] = np.nan
    for bad in (broken, good.astype(np.float32), good.astype(">f8"), good[:2], good[:, :2]):
        assert shipped(QUAD, bad)[1] is None
    # The size budget: ε = 0 for both, p × bits = 16 × 256 = 4096 and 16 × 257.
    for power, expected in ((255, 0), (256, None)):
        x = np.eye(17, 16)
        fit = fitted(x)
        x[0, 0], u = 2.0**-power, np.eye(16)
        u[0, 0] = 2.0**power
        fit.r_inv = u
        assert Reference(x, u).epsilon == 0
        assert prediction_covariance_error_bound(fit) == expected
    print("unit, order and sign invariance, malformed inputs and the 4096-bit budget: as declared")


def check_intervals() -> None:
    row = np.array([1.0, 0.3, -0.7, 0.2])
    honest = shipped(*scaled(0.25))[0]
    for name, x, u, *_ in cases():
        if name in ("scale_low_pass", "scale_high_pass"):
            fit, value = shipped(x, u)
            ref = Reference(x, u)
            q = exact([row])[0]
            h, stored = form(q, ref.inv, q), form(q, ref.cov, q)
            assert abs((1 + stored) / (1 + h) - 1) <= value * h / (1 + h)
            ci = fit.standard_error(row) / honest.standard_error(row) - 1
            one = math.sqrt((1 + stored) / (1 + h)) - 1
            print(f"{name}: relative half-width change, mean interval {ci:+.3e}, one run {one:+.3e}")


def check_query_rounding() -> None:
    """Characterize what the bound excludes: binary64 evaluation of q U."""
    grid = np.linspace(-1, 1, 41)
    for k in (8, 16, 20, 24):
        x = collinear(k)
        fit, value = shipped(x)
        ref = Reference(x, fit.r_inv)
        worst = max(
            abs(F(fit.prediction_leverage(r)) / form(q := exact([r])[0], ref.inv, q) - 1)
            for a in grid
            for r in [np.array([1.0, a, a + 2.0**-k * 0.3])]
        )
        over = max(fit.prediction_leverage(r) for r in x) / float(fit.leverage.max()) - 1
        print(f"collinear {k}: epsilon {float(value):.2e}, evaluated leverage error {float(worst):.2e},"
              f" top training row over max_leverage {over:+.2e}")
    # Orthogonal two-level columns with the correctly rounded factor: only 1/√12 is inexact.
    a, w = np.tile([-1.0, -1, 1, 1], 3), np.tile([-1.0, 1, -1, 1], 3)
    d, c = 2.0**-36, 1 / math.sqrt(12)
    x = np.column_stack((np.ones(12), a, a + d * w))
    value = shipped(x, np.array([[c, 0, 0], [0, c, -c / d], [0, 0, c / d]]))
    r = np.array([1.0, 1 / 3, 1 / 3 + 0.3 * d])
    q = exact([r])[0]
    error = F(value[0].prediction_leverage(r)) / form(q, inverse(mul(tr(exact(x)), exact(x))), q) - 1
    print(f"rounded exact factor: epsilon {float(value[1]):.2e}, evaluated leverage error {float(error):+.2e}")


def check_support_slack() -> None:
    """Characterize a tested run that support() labels hidden_extrapolation.

    Support allows 1e-9 relative leverage error and the covariance check allows 1e-8.
    """
    runs = [(2, 19999998), (5, 50000003), (7, 70000001), (0, 4), (0, 0), (5, 50000000)]
    units = [
        StudyUnit(str(i), None, {"A": str(a), "B": str(b)}, [float(i * 7 % 5)], True)
        for i, (a, b) in enumerate(runs)
    ]
    result = fit_study_effects(
        units, ["A", "B"], Scale.RAW, model="main_effects", declared_numeric=["A", "B"],
        test_level=0.05, power=0.8,
    )
    fit = result.predictor.fit
    value = prediction_covariance_error_bound(fit)
    ref = agrees(fit.x, fit.r_inv, value)
    rows = exact(fit.x)
    largest = max(form(q, ref.inv, q) for q in rows)
    row = fit.x[3]
    h = form(rows[3], ref.inv, rows[3])
    support = result.predictor.predict({"A": float(row[1]), "B": float(row[2])})["support"]
    assert h == largest and abs(ref.relative_error(rows[3])) <= value
    parts = {
        "epsilon": value,
        "stored factor, exact arithmetic": ref.relative_error(rows[3]),
        "stored factor, evaluated": F(support["leverage"]) / h - 1,
        "max_leverage from Q": F(support["max_leverage"]) / largest - 1,
    }
    print(f"tested run 3 (exact leverage is the largest): support says {support['status']}")
    for name, v in parts.items():
        print(f"  {name}: {float(v):+.2e}")


def main() -> None:
    check_fixtures()
    check_float_control()
    check_honest_and_perturbed()
    check_invariance_and_policy()
    check_intervals()
    check_query_rounding()
    check_support_slack()
    for k in FROZEN:
        same = np.array_equal(fitted(collinear(k)).r_inv, upper(FROZEN[k]))
        print(f"frozen factor {k} equals this machine's QR: {same}")
    print("all assertions passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--json"]:
        print(json.dumps(fixtures(), indent=1))
    elif sys.argv[1:] == ["--tokens"]:
        print("\n\n".join(map(lean_text, fixtures())))
    else:
        main()
