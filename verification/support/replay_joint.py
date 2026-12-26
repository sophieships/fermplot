"""Check joint sign decisions with independently constructed rational witnesses."""

import math
from collections.abc import Iterator
from fractions import Fraction
from itertools import product
from random import Random

from checker import check_records

from app.services.balance.kernel.rate_weights import _jointly_positive

type Vector = tuple[Fraction, ...]
type Effect = tuple[Fraction, Fraction, float]


def value(form: Vector, point: Vector) -> Fraction:
    return form[0] + sum((a * x for a, x in zip(form[1:], point, strict=True)), Fraction())


def certificate(f: Vector, g: Vector) -> tuple[bool, Vector]:
    """Construct a point or separating weights by enumeration, without sorting slopes."""
    points = product((Fraction(), Fraction(1)), repeat=len(f) - 1)
    corners = [(value(f, p), value(g, p), p) for p in points]
    x, y, p = max((v for v in corners if v[0] > 0), key=lambda v: v[1] / v[0])
    if y > 0:
        return True, p
    u, v, q = max(corners, key=lambda s: x * s[1] - y * s[0])
    if x * v <= y * u:
        return False, (-y, x)
    # Along p to q the second form crosses zero before the first reaches zero.
    share = (-y / (v - y) + x / (x - u)) / 2
    return True, tuple(a + share * (b - a) for a, b in zip(p, q, strict=True))


def record(f: Vector, g: Vector, decision: bool, witness: Vector) -> str:
    def ratios(data: Vector) -> Iterator[int]:
        for item in data:
            yield from item.as_integer_ratio()

    return " ".join(map(str, [len(f) - 1, *ratios(f), *ratios(g), int(decision), *ratios(witness)]))


def cases() -> Iterator[tuple[Fraction, Fraction, list[Effect]]]:
    one = Fraction(1)
    yield one, one, []
    for gap in [-one / 2**120, Fraction(), one / 2**120, one]:
        yield one, 2 + gap, [(2 * one, -4 * one, 1.0), (one, Fraction(), 1.0)]
    # The cheap move alone can reach positive total. Taking the first move instead cannot.
    for reverse in (False, True):
        moves = [(10 * one, -one, 1.0), (one, -10 * one, 1.0)]
        yield one, 3 * one, moves[::-1] if reverse else moves
    for width in (math.ulp(0.0), 0.1, 2.0**900):
        slope = one / Fraction(str(width))
        for gap in (-one, Fraction(), one):
            yield one / 2, one / 2 + gap / 2**80, [(slope, -slope, width)]
    rng = Random(90211)

    def coefficient() -> Fraction:
        return Fraction(rng.randint(-8, 8), rng.randint(1, 4))

    for _ in range(240):
        effects = [
            (coefficient(), coefficient(), rng.choice([0.125, 0.7, 1.0, 2.0]))
            for _ in range(rng.randint(1, 4))
        ]
        yield abs(coefficient()) + one / 3, abs(coefficient()) + one / 5, effects


def form(top: Fraction, terms: Iterator[Fraction]) -> Vector:
    parts = tuple(terms)
    return (top - sum(c for c in parts if c > 0), *parts)


def main() -> None:
    good, bad = {}, {}
    yes = interior = 0
    for i, (rate, total, effects) in enumerate(cases()):
        f = form(rate, (a * Fraction(str(width)) for a, _, width in effects))
        g = form(total, (b * Fraction(str(width)) for _, b, width in effects))
        decision = _jointly_positive(rate, total, effects)
        expected, witness = certificate(f, g)
        if decision != expected:
            raise AssertionError(f"case {i}: {f}, {g} gave {decision}, expected {expected}")
        yes += decision
        interior += decision and any(0 < x < 1 for x in witness)
        good[f"joint {i}"] = record(f, g, decision, witness)
        wrong = (Fraction(1), Fraction()) if decision else (Fraction(1, 2),) * len(effects)
        bad[f"opposite decision {i}"] = record(f, g, not decision, wrong)
    bad.update(
        {
            "zero weights": "0 0 1 1 1 0 0 1 0 1",
            "negative weight": "0 2 1 1 1 0 -1 1 1 1",
            "point outside box": "1 -1 1 1 1 1 1 0 1 1 2 1",
            "zero denominator": "0 1 0 1 1 1",
            "negative denominator": "0 -1 -1 1 1 1",
            "missing coordinate": "1 1 1 0 1 1 1 0 1 1",
            "unknown flag": "0 1 1 1 1 7",
            "extra token": good["joint 0"] + " 1",
        }
    )
    # At this separation treating 0.1 as the exact binary fraction would change the answer.
    binary = 10 * Fraction(0.1)
    half = Fraction(1, 2)
    bad["binary width"] = record(
        (half - binary, binary), (half + half**80, -binary), True, (half + half**81,)
    )
    check_records("joint", good, bad)
    print(
        f"Lean accepted {yes} joint points ({interior} fractional), "
        f"{len(good) - yes} separating weights and rejected {len(bad)} invalid records"
    )


if __name__ == "__main__":
    main()
