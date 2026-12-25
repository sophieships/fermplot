"""Replay both optimization goals and check the chosen rows with rational arithmetic."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from itertools import product
from pathlib import Path
from random import Random

import numpy as np
from app.core.response_objective import ResponseObjective
from app.services.effects.fit import Refusal
from app.services.effects.fit.canonical import quadratic_coefficients
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from app.services.effects.fit.optimum import search_optima
from support_oracle import Oracle
from support_repro import fit

EPSILON = Fraction(1, 10**9)


def cases():
    """Recreate the gap and slope samples from the case 63 comparison."""
    rng = Random(7)
    for power, index in product(range(3, 11), range(24)):
        gap = Decimal(rng.randrange(100000, 1000000)).scaleb(-power - 5)
        start = Decimal(rng.choice([0, 0, 1, 20, 37]))
        # The comparison took every second draw, including the base and gap.
        if index % 2:
            rows = [
                (format(x, "f"),) for x in (start, start + gap, start + 1, start + 1)
            ]
            for j, y in enumerate(((5, 6, 7, 9), (9, 2, 4, 1), (1, 8, 3, 3))):
                yield f"gap 1e-{power}, design {index // 2}, readings {j}", rows, y
    for index in range(30):
        power = rng.randrange(16, 24)
        rows = [
            (str(4 * x), str(x * 2**power + delta))
            for x, delta in product(range(-1, 2), repeat=2)
        ] * 2
        yield (
            f"slope 2^{power}, design {index}",
            rows,
            [rng.randrange(50) for _ in rows],
        )


def compare(p, goal, old, new, counts):
    if old == new:
        return
    counts["changed"] += 1
    sign = 1 if goal == ResponseObjective.MINIMIZE else -1
    before, after = [
        p.predict(dict(zip(p.design.factors, point, strict=True)))["estimate"]
        for point in (old, new)
    ]
    if sign * (after - before) <= 0:
        return
    counts["worse"] += 1
    matrix, (linear,) = quadratic_coefficients(p.design, p.fit.beta, [()])
    scale = max(np.abs(matrix).max(), np.abs(linear).max()) or 1.0
    points = np.array([old, new])
    scores = (points * (linear / scale + points @ (matrix / scale))).sum(axis=1)
    # The documented tolerance is at least 1e-9 for every best score.
    if abs(scores[1] - scores[0]) <= 1e-9:
        counts["worse_within_tie_floor"] += 1
    if prediction_covariance_error_bound(p.fit) is None:
        counts["worse_without_covariance_bound"] += 1


def replay(previous):
    results = {}
    counts = Counter(searches=0, wrong_flags=0, outside=0)
    for name, rows, readings in cases():
        fit_result = fit(rows, "full_quadratic", number=True, readings=readings)
        if isinstance(fit_result, Refusal):
            counts["refused_designs"] += 1
            continue
        p = fit_result.predictor
        oracle = Oracle(p.fit.x)
        for goal in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE):
            key = f"{name}, {goal.value}"
            found = search_optima(
                p.design, p.fit, p.settings, model="full_quadratic", objective=goal
            )
            if set(found) != {()}:
                raise AssertionError(f"{key}: expected one optimum")
            answer = found[()]
            point = [answer["coded"][axis] for axis in p.design.factors]
            row = p.design.row(dict(zip(p.design.codes, point, strict=True)))
            ratio = oracle.leverage(row) / oracle.top
            counts["searches"] += 1
            counts["wrong_flags"] += bool(answer["on_leverage_boundary"]) != (
                ratio >= 1 - EPSILON
            )
            counts["outside"] += ratio > 1 + EPSILON or any(abs(x) > 1 for x in point)
            if previous is not None:
                compare(p, goal, previous[key], point, counts)
            results[key] = point
    if not results or (previous is not None and previous.keys() != results.keys()):
        raise AssertionError("the sets of completed searches differ or are empty")
    return results, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--record", type=Path, help="save the baseline coordinates")
    action.add_argument(
        "--compare", type=Path, help="check against a baseline on this host"
    )
    args = parser.parse_args()
    baseline = None if args.record else json.loads(args.compare.read_text())
    results, counts = replay(baseline)
    print(json.dumps(counts, sort_keys=True))
    if args.record:
        args.record.write_text(json.dumps(results))
    elif counts["wrong_flags"] or counts["outside"]:
        raise AssertionError("incorrect boundary flag or unsupported choice")


if __name__ == "__main__":
    main()
