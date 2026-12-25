"""Measure first prediction, first box and cached predictions on the same fit."""

import json
from decimal import Decimal
from itertools import product
from random import Random
from statistics import median
from time import perf_counter_ns

from app.services.effects.fit import EffectsPredictor, check_equipment_setting
from support_repro import fit


def design(n, measured, rng):
    points = [tuple(map(str, values)) for values in product((-1, 1), repeat=n)]
    for i, sign in product(range(n), (-1, 1)):
        points.append(tuple(str(sign if j == i else 0) for j in range(n)))
    points += [("0",) * n] * 4
    if measured:
        points.extend(
            tuple(str(Decimal(rng.randint(-99, 99)) / 100) for _ in range(n))
            for _ in range(12)
        )
    return fit(points, "full_quadratic", True).predictor


def sample(n, measured):
    rng = Random(9315 + n)
    initial = design(n, measured, rng)
    rows, columns = initial.fit.x.shape
    if columns != (1 + n) * (2 + n) // 2:
        raise AssertionError(f"unexpected column count {columns}")

    def fresh():
        return EffectsPredictor(initial.design, initial.fit, initial.settings)

    names = initial.design.factors
    center = dict.fromkeys(names, 0.0125)
    physical = dict.fromkeys(names, "0.0125")
    widths = dict.fromkeys(names, "0.00001")
    queries = [{name: rng.uniform(-1, 1) for name in names} for _ in range(120)]
    point_ns, box_ns = [], []
    for _ in range(3):
        start = perf_counter_ns()
        result = fresh().predict(center)
        point_ns.append(perf_counter_ns() - start)
        if result["support"]["status"] not in ("tested", "untested"):
            raise AssertionError("interior point refused")
        start = perf_counter_ns()
        answer = check_equipment_setting(fresh(), [], physical, half_widths=widths)
        box_ns.append(perf_counter_ns() - start)
        if (
            answer["center"]["status"] != "pass"
            or answer["tolerance"]["status"] != "pass"
        ):
            raise AssertionError("interior box refused")
    predictor = fresh()
    predictor.predict(center)
    start = perf_counter_ns()
    labels = [predictor.predict(q)["support"]["status"] for q in queries]
    cached_ns = (perf_counter_ns() - start) / len(queries)
    print(
        json.dumps(
            {
                "columns": columns,
                "rows": rows,
                "measured": measured,
                "first_ms": median(point_ns) / 1e6,
                "box_ms": median(box_ns) / 1e6,
                "cached_ms": cached_ns / 1e6,
                "labels": labels,
            }
        )
    )


if __name__ == "__main__":
    for factors, measured_levels in product((1, 3, 6), (False, True)):
        sample(factors, measured_levels)
