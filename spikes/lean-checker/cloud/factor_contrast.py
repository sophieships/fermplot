"""Separate rounding of a numeric level from the eight-run contrast in case 43."""

from fractions import Fraction
from math import isclose
from platform import machine, system

from app.services.effects.fit import Scale, StudyUnit, fit_study_effects

B_LEVELS = {
    "decimal": ("0.70", "0.71", "0.92", "0.90"),
    "dyadic": ("0", "0.125", "1", "0.75"),
}
SHIFT = Fraction(1, 2**24)


def contrast(levels, readings):
    """Eliminate the B slope from two differences across D at fixed A and C."""
    u, v = levels[1] - levels[0], levels[3] - levels[2]
    low, high = readings[1] - readings[0], readings[3] - readings[2]
    return (v * low - u * high) / (v - u)


def check(label, levels, shift):
    readings = (Fraction(0), 1 + shift, Fraction(2), shift)
    physical = contrast(tuple(map(Fraction, levels)), readings)
    if physical != shift or any(Fraction(float(y)) != y for y in readings):
        raise AssertionError("wrong contrast or inexact response in the fixture")

    units = []
    for i, (b, y) in enumerate(zip(levels, readings, strict=True)):
        for c in ("-1", "1"):
            point = {
                "A": "0.7" if i < 2 else "0.9",
                "B": b,
                "C": c,
                "D": "1" if i % 2 else "-1",
            }
            units.append(StudyUnit(str(len(units)), None, point, [float(y)], True))
    result = fit_study_effects(
        units,
        tuple("ABCD"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        declared_numeric=tuple("ABCD"),
    )
    if result.model != "main_effects":
        raise AssertionError("expected the additive model")
    matrix = result.predictor.fit.x
    if matrix.shape != (8, 5) or matrix[:, 4].tolist() != [-1, -1, 1, 1] * 2:
        raise AssertionError("unexpected row or factor ordering")
    stored = contrast(tuple(map(Fraction, matrix[::2, 2].tolist())), readings)
    (term,) = (t for t in result.terms if t.factors == ("D",))
    (effect,) = (e for e in result.effects if e.factor == "D")
    if shift and not (
        effect.resolved
        and term.resolved
        and isclose(effect.estimate, float(shift), rel_tol=1e-7)
    ):
        raise AssertionError("a genuine contrast was lost")
    if not shift and label == "dyadic" and (stored or effect.resolved or term.resolved):
        raise AssertionError("the exactly representable control changed")
    print(
        f"{label} physical={physical} stored={stored} estimate={effect.estimate:.17g} "
        f"p={term.p_value} term={term.resolved} contrast={effect.resolved}"
    )


if __name__ == "__main__":
    print(system(), machine())
    for name, levels in B_LEVELS.items():
        for delta in (Fraction(0), SHIFT, -SHIFT):
            check(name, levels, delta)
