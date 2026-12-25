"""Separate exact physical membership from exact support of the stored row."""

import json
from decimal import Decimal, localcontext
from fractions import Fraction
from math import prod

from app.services.effects.fit import (
    Scale,
    StudyUnit,
    check_equipment_setting,
    coded_value,
    fit_study_effects,
)
from support_repro import Oracle

LEVELS = ("1000000", "1000000.000001", "1000001", "1000001")
LIMIT = Fraction(1_000_000_001, 1_000_000_000)
POINTS = (
    "1000000.0000010000000005",
    "1000000.00000100000000050000049",
    "1000000.00000100000000050000050",
)
WIDTHS = ("0", "1e-6", "1e-8", "1e-9", "1e-10", "1e-11", "1e-12", "1e-13", "1e-15")


def physical_excess(x, levels=LEVELS):
    """Compute leverage by interpolating three independent level means."""
    nodes = tuple(map(Fraction, levels[:3]))
    weights = [prod((x - y) / (t - y) for y in nodes if y != t) for t in nodes]
    # The last mean has two observations. Each singleton has leverage one.
    h = weights[0] ** 2 + weights[1] ** 2 + weights[2] ** 2 / 2
    return h / LIMIT - 1


def rounded_boundary():
    """Reproduce the last inside bisection point and its decimal serialization."""
    lo = Fraction(LEVELS[0])
    hi = lo + Fraction(1, 60)
    if not physical_excess(lo) < 0 < physical_excess(hi):
        raise AssertionError("missing crossing")
    for _ in range(70):
        mid = (lo + hi) / 2
        if physical_excess(mid) > 0:
            hi = mid
        else:
            lo = mid
    with localcontext(prec=30):
        sent = str(Decimal(lo.numerator) / Decimal(lo.denominator))
    if not physical_excess(lo) < 0 < physical_excess(Fraction(sent)):
        raise AssertionError("decimal serialization did not cross the limit")
    return sent


def check_points(levels, points, widths):
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": v},
            [float((7 * i) % 5)],
            True,
            center=v not in (levels[0], levels[-1]),
        )
        for i, v in enumerate(levels)
    ]
    result = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        model="full_quadratic",
        test_level=0.05,
        power=0.8,
        declared_numeric=("A",),
    )
    p = result.predictor
    coding = p.design.coding["A"]
    stored = Oracle(p.fit.x)
    rows = set()
    for point in points:
        x = Fraction(point)
        exact = physical_excess(x, levels)
        code = coded_value(coding, Decimal(point))
        once = float((x - Fraction(coding.center)) / Fraction(coding.half_range))
        row = p.design.row({0: code})
        rows.add(tuple(row.tolist()))
        excess = stored.leverage(row) / (stored.top * LIMIT) - 1
        if code != once or (exact > 0) != (point == points[-1]) or excess >= 0:
            raise AssertionError(f"unexpected rounding or reference sign at {point}")
        checks = {}
        center_reason = None
        for width in widths:
            width = format(Decimal(width), "f")
            answer = check_equipment_setting(
                p, [], {"A": point}, half_widths={"A": width}
            )
            if width == "0":
                center_reason = answer["center"]["reason"]
            checks[width] = [answer["center"]["status"], answer["tolerance"]["status"]]
        print(
            json.dumps(
                {
                    "point": point,
                    "binary64": code.hex(),
                    "stored_label": p.predict({"A": code})["support"]["status"],
                    "zero_width_reason": center_reason,
                    "physical_excess": float(exact),
                    "stored_excess": float(excess),
                    "center_and_tolerance": checks,
                }
            )
        )
    if len(rows) != 1:
        raise AssertionError("queries no longer share a stored model row")


if __name__ == "__main__":
    if rounded_boundary() != POINTS[-1]:
        raise AssertionError("the generated input has changed")
    check_points(LEVELS, POINTS, WIDTHS)
    coincident = ("20", "20.00000000573765", "21", "21")
    check_points(coincident, (coincident[1], "20.000000005737650049"), ("0", "1e-18"))
