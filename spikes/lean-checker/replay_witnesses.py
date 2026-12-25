"""Replay actual support disagreements through both Lean decision procedures.

The QR checker may abstain. A certified inverse settles each exact model row.
The positive-width examples use a single varying linear coordinate, so convexity
puts both leverage extrema among the two endpoints and the unconstrained vertex.
"""

import subprocess
from decimal import Decimal, localcontext
from fractions import Fraction as F
from itertools import chain
from math import lcm
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from app.services.effects.fit.design import coded_value
from app.services.effects.fit.equipment_bounds import _row

import support_repro as fitted
import support_sign as outside
from check_covariance import Reference
from replay_covariance import require
from replay_support import SLACK, model, text

HERE = Path(__file__).resolve().parent


def check(executable, data, expected):
    with TemporaryDirectory() as tmp:
        path = Path(tmp, "request")
        path.write_text(data)
        result = subprocess.run([HERE / ".build" / executable, path], capture_output=True, text=True)
        code = 2 if expected in ("malformed", "invalid") else 0
        require((result.returncode, result.stdout.strip()) == (code, expected),
                f"{executable}: expected {expected}, got {result.returncode} {result.stdout} {result.stderr}")


def box_input(ref, center, radius):
    denominator = lcm(*(v.denominator for row in ref.inv for v in row))
    certificate = [int(v * denominator) for row in ref.inv for v in row]
    parts = ("row-box-v1", len(ref.x), len(center), *chain.from_iterable(ref.x), *center, *radius,
             SLACK, denominator, *certificate)
    return " ".join(map(str, parts))


def compare(name, prediction, query, status, reference):
    fit = prediction.fit
    ref = Reference(fit.x, fit.r_inv)
    answer = model(ref, ref.epsilon, SLACK, query)
    require(answer in (reference, "unresolved"), f"{name}: QR certificate contradicted the reference")
    check("support", text(ref, ref.epsilon, SLACK, query), answer)
    check("row-box", box_input(ref, query, [0] * len(query)), reference)
    print(f"{name}: shipped {status}, QR {answer}, exact inverse {reference}, error {float(ref.epsilon):.3g}")
    return ref


def training_rows():
    for name, (points, kind, number, i) in fitted.CASES.items():
        p = fitted.fit(points, kind, number).predictor
        label = fitted.by_natural(p, points[i]).status
        query = list(map(F, p.fit.x[i].tolist()))
        compare(name, p, query, label, "within")


def boundary(name, spec, copies=1, half_width=None):
    i, n, k, a, b = spec
    points = outside.natural(outside.pattern(i, n, copies), k)
    p = outside.fit(points).predictor
    q = [F(1), *map(F, outside.coded(a, b, k))]
    status = outside.by_text(p, a, b).status
    exact = outside.Oracle(p.fit.x.tolist())
    v = F(b) / 2**(k + 2)
    require(exact.excess(q) > 0 and exact.excess((1, F(a) / 4, v)) > 0, f"{name}: not outside")
    ref = compare(name, p, q, status, "beyond")
    if half_width is None:
        return

    # The vertex formula is rational even when the two boundary roots are irrational.
    y, r = F(a) / 4, F(half_width) / 2**(k + 2)
    h = ref.inv
    vertex = -(h[2][0] + h[2][1] * y) / h[2][2]
    least = exact.excess((1, y, max(v - r, min(vertex, v + r))))
    require(least > 0, f"{name}: box includes a supported row")
    _, tol = outside.equipment(p, a, b, "0", half_width)
    with localcontext(prec=80):
        ends = [(Decimal(a), Decimal(a)), (Decimal(b) - Decimal(half_width), Decimal(b) + Decimal(half_width))]
    coded = tuple(tuple(coded_value(p.design.coding[key], value) for value in pair)
                  for key, pair in zip("AB", ends, strict=True))
    bounds = [(F(lo), F(hi)) for lo, hi in _row(p, None, coded).tolist()]
    require(bounds[:2] == [(1, 1), (y, y)], f"{name}: unexpected model row")
    for low, high in ((v - r, v + r), bounds[2]):
        mid, rad = (low + high) / 2, (high - low) / 2
        slope = h[2][0] + h[2][1] * y + h[2][2] * mid
        lower = exact((1, y, mid)) - 2 * rad * abs(slope)
        require(lower > (1 + SLACK) * exact.top, f"{name}: inconclusive lower bound")
        check("row-box", box_input(ref, [1, y, mid], [0, 0, rad]), "beyond")
    for t in (v - r, v, v + r):
        check("row-box", box_input(ref, [1, y, t], [0, 0, 0]), "beyond")
    print(f"{name}: reported {tol['status']}, minimum relative excess {float(least):.4g}, "
          "Lean certifies both exact-decimal and rounded row boxes beyond")


def controls():
    x = np.array([[1., -1.], [1., 1.]])
    ref = Reference(x, np.eye(2))
    good = box_input(ref, [1, 0], [0, 1])
    check("row-box", good, "within")
    check("row-box", box_input(ref, [1, 0], [0, 2]), "unresolved")
    check("row-box", box_input(ref, [1, 0], [0, -1]), "invalid")
    check("row-box", good.rsplit(" ", 1)[0] + " 0", "invalid")
    check("row-box", good + " within", "malformed")


if __name__ == "__main__":
    controls()
    training_rows()
    for name, case in outside.CASES.items():
        boundary(name, case)
    boundary("128 rows", (1, 8, 20, "0.5", "524290.287955870810267322"), 16, "0.000000001")
    boundary("4096 rows", (1, 8, 22, "3", "12582910.866281418194734352"), 512, "0.00000001")
