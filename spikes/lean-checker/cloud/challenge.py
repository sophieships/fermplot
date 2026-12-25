"""Compare model-row support, the covariance check and the equipment verdict."""

import argparse
import json
import platform
from decimal import Decimal, localcontext
from fractions import Fraction

import numpy as np
import scipy

import support_sign as sign
from app.services.effects.fit.design import coded_value
from app.services.effects.fit.equipment_bounds import PredictionSurface, _row
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound

CASES = (
    (16, 20, "0.5", "524290.287955870810267322", "0.000000001"),
    (512, 22, "3", "12582910.866281418194734352", "0.00000001"),
)


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def minimum_excess(oracle, a, lo, hi):
    """Minimize over the varying coordinate, including an interior vertex."""
    h = oracle.adj
    vertex = -(h[2][0] + a * h[2][1]) / h[2][2]
    return oracle.excess((1, a, max(lo, min(vertex, hi))))


def check(copies, k, a, b, radius, candidate):
    rows = sign.natural(sign.pattern(1, 8, copies), k)
    p = sign.fit(rows).predictor
    oracle = sign.Oracle(p.fit.x.tolist())
    surface = PredictionSurface(p, None)
    with localcontext(prec=80):
        left, right = Decimal(b) - Decimal(radius), Decimal(b) + Decimal(radius)
    ends = ((Decimal(a), Decimal(a)), (left, right))
    box = tuple(
        tuple(coded_value(p.design.coding[key], value) for value in values)
        for key, values in zip("AB", ends, strict=True)
    )
    bounds = _row(p, None, box)
    q = Fraction(a) / 4
    scale = 2 ** (k + 2)
    require(bounds[:2].tolist() == [[1, 1], [q, q]], "unexpected constant columns")
    lo, hi = map(Fraction, bounds[2].tolist())
    require(lo < hi, "rounded interval collapsed")
    natural = minimum_excess(oracle, q, Fraction(left) / scale, Fraction(right) / scale)
    rounded = minimum_excess(oracle, q, lo, hi)
    require(min(natural, rounded) > 0, "box includes a supported point")

    gate = prediction_covariance_error_bound(p.fit)
    named = sign.by_text(p, a, b).status
    center, tolerance = sign.equipment(p, a, b, "0", radius)
    direct = bool(surface.passes(None, box))
    interior = ((0.0, 0.0), (-1e-12, 1e-12))
    require(surface.passes(None, interior), "interior control failed")
    print(
        json.dumps(
            {
                "rows": len(rows),
                "min_relative_excess_decimal": float(natural),
                "min_relative_excess_rounded": float(rounded),
                "covariance_bound": None if gate is None else float(gate),
                "named_support": named,
                "center": center["status"],
                "reason": center["reason"],
                "tolerance": tolerance["status"],
                "direct_box_pass": direct,
                "interior_pass": True,
            },
            sort_keys=True,
        )
    )
    if gate is None:
        require(center["reason"] == "covariance_unresolved", "wrong withholding reason")
        require(
            center["status"] == tolerance["status"] == "unresolved", "gate bypassed"
        )
    if candidate:
        require(named == "hidden_extrapolation", "named point accepted")
        require(not direct, "outside box accepted")
        require(
            not p.region.exact_support.covers(bounds), "integer guard accepted outside"
        )
        require(
            p.region.exact_support.covers(_row(p, None, interior)),
            "integer control failed",
        )
        if gate is not None:
            require(
                center["reason"] == "hidden_extrapolation", "wrong violation reason"
            )
            require(
                center["status"] == tolerance["status"] == "violation",
                "violation missed",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", action="store_true", help="require the correction"
    )
    args = parser.parse_args()
    print(
        json.dumps(
            {
                "system": platform.system(),
                "arch": platform.machine(),
                "python": platform.python_version(),
                "numpy": np.__version__,
                "scipy": scipy.__version__,
                "candidate": args.candidate,
            }
        )
    )
    for case in CASES:
        check(*case, args.candidate)


if __name__ == "__main__":
    main()
