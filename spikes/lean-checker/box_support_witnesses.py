"""Compare fixed outside boxes and nearby controls before and after the exact test."""

import math
from collections import Counter
from fractions import Fraction as F
from itertools import product
from unittest.mock import patch

import numpy as np
from app.services.effects.fit.equipment_bounds import (
    PredictionSurface,
    _projections,
    _row,
)
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound

import support_sign as sign
from box_support import LeverageLimit

PASSES = PredictionSurface.passes


# Shipped predictor on the support_sign reproducers
BOXES = {  # pattern, distinct runs, copies, k, A, B, B half widths
    "128 runs": (1, 8, 16, 20, "0.5", "524290.287955870810267322", ("1e-10", "1e-9")),
    "4096 runs": (
        1,
        8,
        512,
        22,
        "3",
        "12582910.866281418194734352",
        ("1e-10", "1e-9", "1e-8"),
    ),
    "gated, 8 runs": (21, 8, 1, 23, "3", "25165822.080645148524673611", ("1e-18",)),
}


def wire(p, limit, error):
    assert not p.design.blocked
    region, seen = p.region, Counter()
    cut = limit.screen(error) if error is not None else -math.inf
    shipped = region.support
    region.leverage_limit = math.inf

    def support(point, leverage, *, block=None):
        row = p.design.row(dict(enumerate(point)))
        result = shipped(point, leverage, block=block)
        if (
            limit.decide(np.column_stack((row, row))).within is not True
            and result["status"] != "outside_range"
        ):
            result = {**result, "status": "hidden_extrapolation"}
        return result

    def passes(self, block, box):
        row = _row(self.predictor, block, box)
        low, high = _projections(row, p.fit.r_inv.T)
        quick = (
            float(np.square(np.maximum(abs(low), abs(high))).sum()) * (1 + 1e-12) <= cut
        )
        seen["screened" if quick else "exact"] += 1
        return (quick or limit.decide(row).within is True) and PASSES(self, block, box)

    region.support = support
    return passes, seen


def check_cases():
    """Shipped labels, exact decisions, and check_equipment_setting() with the proposed wiring."""
    for name, case in BOXES.items():
        check_case(name, *case)


def check_case(name, i, n, copies, k, a, b, widths):
    p = sign.fit(sign.natural(sign.pattern(i, n, copies), k)).predictor
    error = prediction_covariance_error_bound(p.fit)
    limit = LeverageLimit.from_rows(p.fit.x)
    oracle, surface = sign.Oracle(p.fit.x.tolist()), PredictionSurface(p, None)
    assert limit.maximum == oracle.top
    row = np.array([1.0, *sign.coded(a, b, k)])
    point = limit.decide(np.column_stack((row, row)))
    label = sign.baseline_label(p, a, b, k).status
    assert point.within is False and oracle.excess(row) > 0
    print(f"  {name}: center labeled {label}, exact decision past limit")

    def model_box(center, width):
        low, high = (
            sign.coded(a, sign.text(center + s * F(width), 30), k) for s in (-1, 1)
        )
        return tuple(zip(low, high))

    def states(center, width):
        center, width = sign.text(F(center), 18), sign.text(F(width), 18)
        point, tolerance = sign.equipment(p, a, center, "0", width)
        if error is None:
            assert point["reason"] == "covariance_unresolved"
        return point["status"], tolerance["status"]

    for width in widths:
        ends = model_box(F(b), width)
        m = oracle.adj
        vertex = -(m[0][2] + F(ends[0][0]) * m[1][2]) / m[2][2]
        assert not ends[1][0] < vertex < ends[1][1]
        least = min(oracle.excess((1.0, ends[0][0], v)) for v in ends[1])
        got, shipped = limit.decide(_row(p, None, ends)), surface.passes(None, ends)
        assert got.within is False and oracle.excess(got.witness) > 0 and least > 0
        codes = round((ends[1][1] - ends[1][0]) / math.ulp(row[2])) + 1
        print(
            f"    B +- {width}, {codes} codes, least exact excess {float(least):+.2e}:"
            f" shipped box test {shipped}, exact {got.within}"
        )
        result = states(b, width)
        print(f"    reported center and tolerance {result}")
        if error is None:
            assert result == ("unresolved", "unresolved")
        elif label == "hidden_extrapolation":
            assert result == ("violation", "violation")
        else:
            assert shipped or codes == 1
            assert result == ("pass", "pass")

    # Boxes 1/8 of a half width inside the limit must be proved, and 1/8 across it refuted.
    edge = min(oracle.roots(F(a) / 4, F(0)), key=lambda v: abs(v - F(row[2])))
    outward = (
        1
        if oracle((1, F(a) / 4, edge + F(1, 2**40))) > oracle((1, F(a) / 4, edge))
        else -1
    )
    margin = 16 * F(math.ulp(row[2])) * 2 ** (k + 2)
    near = {}
    for factor in (F(9, 8), F(7, 8)):
        center = edge * 2 ** (k + 2) - outward * margin * factor
        box = _row(p, None, model_box(center, margin))
        worst = max(oracle.excess(r) for r in product(*box.tolist()))
        assert limit.decide(box).within == (worst <= 0) == (factor > 1)
        near[center] = "pass" if factor > 1 else "violation"

    passes, seen = wire(p, limit, error)
    with patch.object(PredictionSurface, "passes", passes):
        for width in widths:
            assert not surface.passes(None, model_box(F(b), width))
            expected = "unresolved" if error is None else "violation"
            assert states(b, width) == (expected, expected)
        for center, verdict in near.items():
            assert surface.passes(None, model_box(center, margin)) == (
                verdict == "pass"
            )
            expected_pair = (
                ("unresolved", "unresolved") if error is None else ("pass", verdict)
            )
            assert states(center, margin) == expected_pair
    print(
        f"    wired: {len(widths)} outside boxes rejected, inside and crossing controls checked,"
        f" covariance available {error is not None}, box tests {dict(seen)}"
    )
    assert seen["exact"]
