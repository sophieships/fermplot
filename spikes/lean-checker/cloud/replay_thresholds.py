"""Check both support thresholds independently on two-factor linear fits."""

import math
from collections import Counter
from fractions import Fraction
from itertools import product

import support_sign as reference
from app.services.effects.fit import Refusal
from app.services.effects.fit.equipment_bounds import PredictionSurface
from app.services.effects.fit.optimum import _on_leverage_boundary

EDGE = 1 - Fraction(1, 10**9)
LIMIT = 1 + Fraction(1, 10**9)


def neighbors(center):
    yield center
    for direction in (-math.inf, math.inf):
        x = center
        for _ in range(2):
            x = math.nextafter(x, direction)
            yield x


def check_fit(predictor, counts):
    exact = reference.Oracle(predictor.fit.x.tolist())
    surface = PredictionSurface(predictor, None)
    for threshold, a in product((EDGE, LIMIT), (-0.625, -0.25, 0.125, 0.375, 0.75)):
        # Only the locations of the proposed test points use approximate roots.
        for root in exact.roots(Fraction(a), threshold / LIMIT - 1):
            if abs(root) > 1:
                continue
            for b in neighbors(float(root)):
                if abs(b) > 1:
                    continue
                query = {"A": a, "B": b}
                relative = exact((1, a, b)) / exact.top
                actual = predictor.predict(query)["support"]["status"]
                marked = _on_leverage_boundary(predictor, query, None)
                if (actual in reference.SUPPORTED) != (relative <= LIMIT):
                    raise AssertionError((query, relative, "support", actual))
                if bool(marked) != (relative >= EDGE):
                    raise AssertionError((query, relative, "boundary", marked))
                counts["points"] += 1
                counts["supported"] += relative <= LIMIT
                counts["at_or_above_edge"] += relative >= EDGE
            for ra, rb in ((0, 0), (1, 1), (0, 3)):
                box = tuple(
                    (x - r * math.ulp(x), x + r * math.ulp(x))
                    for x, r in ((a, ra), (float(root), rb))
                )
                # For a linear row the convex quadratic attains a maximum at a corner.
                peak = max(exact((1, x, y)) for x, y in product(*box))
                within = peak <= LIMIT * exact.top
                passed = surface.passes(None, box)
                if passed and not within:
                    raise AssertionError((box, peak / exact.top, "outside box passed"))
                counts["boxes"] += 1
                counts["box_passes"] += passed
                counts["within_but_withheld"] += within and not passed


def main():
    counts = Counter()
    for seed, k in product(range(7), (1, 8, 15, 19, 21, 23, 26, 32)):
        result = reference.fit(reference.natural(reference.pattern(seed, 8), k))
        if isinstance(result, Refusal):
            raise TypeError((seed, k, "unexpected refusal", result))
        counts["fits"] += 1
        try:
            check_fit(result.predictor, counts)
        except AssertionError as e:
            raise AssertionError(f"seed={seed}, k={k}: {e}") from e
    if not (
        0 < counts["supported"] < counts["points"]
        and 0 < counts["box_passes"] < counts["boxes"]
        and 0 < counts["at_or_above_edge"] < counts["points"]
    ):
        raise AssertionError("missing decisions on both sides of the thresholds")
    print(dict(counts))


if __name__ == "__main__":
    main()
