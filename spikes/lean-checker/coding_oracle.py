"""Exact-rational oracle for Effects numeric coding. Synthetic inputs only, no I/O but one capture.

E = correctly rounded (x - center) / half_range (the Lean `nearest64` contract).
D = design code from `_numeric_codes` (numerator exact, quotient at max(28, span + 2) digits).
V = `coded_value` as every settings path calls it (numerator and quotient at ambient 28 digits).
"""

import json
import sys
import math
import random
import timeit
from decimal import ROUND_05UP, Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path
from unittest import mock
from uuid import uuid4

from app.core.response_objective import ResponseObjective
from app.schemas.design_planner import PlannerFactor
from app.schemas.experiment_design import stored_decimal
from app.schemas.study_effects import EffectsNumericCoding
from app.services.design_planner import settings as planner
from app.services.effects.fit import design, equipment, optimum
from app.services.effects.fit.design import StudyUnit, _numeric_codes, coded_value, natural_value
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.optimum import search_optima
from app.services.effects.fit.result import Scale

RNG = random.Random(1224)


def show(label, **values):
    print(f"[{label}]", *(f"{k}={v}" for k, v in values.items()), flush=True)


def nearest(q):
    """Round a rational to binary64, ties to even, in integers only (normal range)."""
    if q == 0:
        return 0.0
    n, d = abs(q.numerator), q.denominator
    s = 53 - (n.bit_length() - d.bit_length())
    while True:
        a, b = (n << s, d) if s >= 0 else (n, d << -s)
        m, r = divmod(a, b)
        if m < 2**53:
            break
        s -= 1
    assert 2**52 <= m
    m += 2 * r > b or (2 * r == b and m & 1)
    value = math.copysign(math.ldexp(m, -s), q)
    assert value == q.numerator / q.denominator  # CPython int division is an independent check
    return value


def dec(n, places):
    return format(Decimal(n).scaleb(-places, None) if abs(n) < 10**27 else Decimal(
        ("-" if n < 0 else "") + str(abs(n)).rjust(places + 1, "0")[:-places] + "."
        + str(abs(n)).rjust(places + 1, "0")[-places:]), "f")


def coding_of(levels, basis=None):
    center, half, codes = _numeric_codes(tuple(levels), basis)
    lo, hi = basis or (min(levels, key=Q), max(levels, key=Q))
    assert Q(center) == (Q(lo) + Q(hi)) / 2 and Q(half) == (Q(hi) - Q(lo)) / 2, "inexact basis"
    return EffectsNumericCoding(kind="numeric", center=center, half_range=half, unit=None), codes


def exact(coding, x):
    return (Q(x) - Q(coding.center)) / Q(coding.half_range)


def remedy(natural, center, half):
    return float((Q(natural) - Q(center)) / Q(half))


def triple(levels, x, basis=None):
    coding, codes = coding_of(levels, basis)
    return codes.get(x), coded_value(coding, Decimal(x)), nearest(exact(coding, x)), coding


def ulps(a, b):
    return round((a - b) / math.ulp(b))


def capture():
    record = json.loads((Path(sys.argv[1]) / "double-round.json").read_text())
    fit = record["effects"]["responses"][0]["fit"]
    raw = fit["factor_coding"]["A"]
    coding = EffectsNumericCoding(kind="numeric", center=Decimal(raw["center"]),
                                  half_range=Decimal(raw["half_range"]), unit=None)
    found = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("natural"), dict) and isinstance(node.get("coded"), dict):
                found.append((node["natural"]["A"], node["coded"]["A"]))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(record["result"])
    x, stored = next(pair for pair in found if len(pair[0]) > 30)
    v, e = coded_value(coding, Decimal(x)), nearest(exact(coding, x))
    assert stored == v != e
    for p in fit["design_points"]:
        assert p["coded"][0] == nearest(exact(coding, p["levels"][0])), "design codes are exact here"
    show("1 capture", x=x, stored=stored.hex(), correct=e.hex(), ulps=ulps(v, e),
         design_points_ok=len(fit["design_points"]))
    # The two neighbors on the 38th place that bracket the midpoint, plus the plain setting.
    mid = (Q(v) + Q(e)) / 2 * Q(raw["half_range"])
    unit = Q(1, 10**38)
    below, above = mid // unit * unit, (mid // unit + 1) * unit
    for name, value in (("below", below), ("above", above), ("one", Q(1))):
        text = dec(int(value * 10**38), 38) if value != 1 else "1"
        a, b = coded_value(coding, Decimal(text)), nearest(exact(coding, text))
        show("1 control", side=name, x=text, app=a.hex(), correct=b.hex(), agree=a == b)


def shortest():
    """q = a/B in lowest terms misses a midpoint m/2^k by at least 1/(B 2^k), k = 54 + e.

    28-digit rounding moves q by at most 10^(adj(q)-27)/2 <= q 10^-27/2, so any failure needs
    B >= 2*10^27/2^54 = 1.11e11 where B divides (high - low) in units of the last place.
    """
    bound = 2 * 10**27 / 2**54
    # In [0.1, 0.125) the binary grid is finest against a fixed decimal exponent: B >= 2e28/2^57.
    start, tried = math.ceil(2 * 10**28 / 2**57) | 1, 0
    for b in range(start, start + 16_000_000, 2):
        tried += 1
        a = pow(2**57 % b, -1, b)
        for n in (a, b - a):
            if 10 * n >= b and 8 * n < b and float(Decimal(n) / Decimal(b)) != n / b:
                half, x = dec(b, 9), dec(n, 9).rstrip("0")
                d, v, e, _ = triple(("-" + half, x, half), x)
                assert d == v != e
                for t in (half, x):
                    assert stored_decimal(t, "x") == t
                show("2 shortest", proven_floor=f"{bound:.4g}", levels=f"-{half},{x},{half}",
                     sig=len(str(b)), app=d.hex(), correct=e.hex(), odd_B_tried=tried)
                return ("-" + half, x, half)
    raise AssertionError("no witness in the scanned range")


GRIDS = [("pH", "6.5", "7.5", 2), ("temp C", "25", "37", 1), ("pH asym", "6.85", "7.32", 3),
         ("inducer mM", "0.05", "1", 4), ("rpm", "200", "1200", 0), ("feed g/L", "0", "500", 2),
         ("feed mg", "12.5", "987.3", 2), ("OD", "0.1", "60", 3), ("DO %", "10", "70", 3)]


def realistic():
    total = bad = 0
    largest = 0
    for name, lo, hi, places in GRIDS:
        step = Q(1, 10**places)
        n = int((Q(hi) - Q(lo)) / step)
        xs = [dec(int((Q(lo) + i * step) * 10**places), places) if places else str(int(Q(lo)) + i)
              for i in range(n + 1)]
        xs = [x for x in xs if Q(lo) < Q(x) < Q(hi)]
        coding, codes = coding_of((lo, *xs, hi))
        misses = [x for x in xs
                  if not codes[x] == coded_value(coding, Decimal(x)) == nearest(exact(coding, x))]
        assert len(set(codes.values())) == len(codes), "distinct settings keep distinct codes"
        total, bad, largest = total + len(xs), bad + len(misses), max(largest, n)
    show("3 realistic", settings=total, mismatches=bad, largest_B=largest, floor="1.11e11")
    assert bad == 0
    # Rotatable composite: alpha rounded to 3..12 places, factorial basis.
    count = 0
    for places in range(3, 13):
        for k in (2, 3, 4, 5, 6):
            alpha = round(Q(2 ** (k / 4)) * 10**places)
            lv = [dec(s, places) for s in (-alpha, -(10**places), 0, 10**places, alpha)]
            for x in lv:
                d, v, e, _ = triple(lv, x, (lv[1], lv[3]))
                assert d == v == e
                count += 1
    show("3 composite", alpha_codes=count, mismatches=0)
    # Chance that a midpoint lies between q and its 28-digit rounding, averaged over settings.
    for digits in (9, 11, 12, 15, 18, 20, 28):
        rate, hits, trials = 0.0, 0, 20_000
        for _ in range(trials):
            b = RNG.randrange(10 ** (digits - 1), 10**digits)
            a = RNG.randrange(1, b)
            r = Decimal(a) / Decimal(b)
            q = Q(a, b)
            rate += float(abs(Q(r) - q) / Q(math.ulp(a / b)))
            hits += float(r) != nearest(q)
        floor = "0 (proved)" if digits <= 11 and 10**digits < 1.11e11 else f"{rate / trials:.2g}"
        show("3 rate", half_range_digits=digits, sampled=trials, seen=hits, per_setting=floor)


def composite(half, x):
    """Fit a two-factor central composite whose axial settings are the ends of the fitted range."""
    sign = {-2: "-" + x, -1: "-" + half, 0: "0", 1: half, 2: x}
    points = [(-1, -1), (-1, 1), (1, -1), (1, 1), (-2, 0), (2, 0), (0, -2), (0, 2), *[(0, 0)] * 3]
    noise = (3, -2, 1, -4, 2, 0, -1, 3, -3, 2, 1)
    units = [StudyUnit(f"{i:02}", None, {"A": sign[a], "B": sign[b]},
                       [5 + 2 * a - b + 0.3 * a * a + e / 50], True, center=(a, b) == (0, 0))
             for i, ((a, b), e) in enumerate(zip(points, noise, strict=True))]
    fitted = fit_study_effects(units, ("A", "B"), Scale.RAW, test_level=0.05, power=0.8,
                               model="full_quadratic", declared_numeric=("A", "B"))
    p = getattr(fitted, "predictor", None)
    assert p is not None, fitted
    assert str(p.design.coding["A"].half_range) == half, "factorial points define the half-range"
    return p


def ask(p, x):
    """Query the tested axial run (x, 0) through each settings path."""
    widths = {"A": "0", "B": "0"}
    r = check_equipment_setting(p, [], {"A": x, "B": "0"}, half_widths=widths)["center"]
    named = p.evaluate({"A": coded_value(p.design.coding["A"], Decimal(x)), "B": 0.0})
    same = p.evaluate({"A": x, "B": "0"})
    best = search_optima(p.design, p.fit, p.settings, model="full_quadratic",
                         objective=ResponseObjective.MAXIMIZE).get(())
    return dict(fit_label=same.support["status"], named=named.support["status"],
                equipment=(r["status"], r["reason"]), estimate_shift=named.estimate - same.estimate,
                optimum=best and (best["natural"]["A"][:12] if isinstance(best["natural"]["A"], str)
                                  else str(best["natural"]["A"]), best["on_box_face"]))


def two_codes():
    # The quotient precision only exceeds 28 when levels span more than 26 places.
    same = 0
    for _ in range(20_000):
        places = RNG.randrange(0, 19)
        half = RNG.randrange(3, 10 ** RNG.randrange(1, 27))
        shift = RNG.randrange(-(10**26), 10**26) if places else 0
        lv = [dec(shift + s, places) if places else str(shift + s)
              for s in (-half, RNG.randrange(-half + 1, half), half)]
        numbers = [Decimal(t) for t in lv]
        if (max(n.adjusted() for n in numbers)
                - min(n.adjusted() - len(n.as_tuple().digits) + 1 for n in numbers) + 2) > 28:
            continue
        d, v, *_ = triple(lv, lv[1])
        assert d == v
        same += 1
    show("4 span<=26", triples=same, design_vs_settings_mismatches=0)
    kinds = {}
    for digits in (27, 28, 29, 33, 38):
        tried = hits = design_wrong = settings_wrong = 0
        for _ in range(4000):
            b = RNG.randrange(10 ** (digits - 1), 10**digits)
            m = RNG.randrange(2**53 + 1, 2**54, 2)
            n = m * b // 2**54 + RNG.randrange(-1, 3)
            half, x = dec(b, 18), dec(n, 18)
            d, v, e, _ = triple(("-" + half, "0", x, half), x)
            tried += 1
            hits += d != v
            design_wrong += d != e
            settings_wrong += v != e
        kinds[digits] = (tried, hits, design_wrong, settings_wrong)
    show("4 near-midpoint", columns="half_range_digits:(tried,D!=V,D!=E,V!=E)", counts=kinds)
    # Axial q in (1, 2): spacing 2^-52, so midpoints are odd multiples of 2^-53.
    root = round(math.sqrt(2) * 2**53)
    for _ in range(200_000):
        b = RNG.randrange(10**27, 10**28)
        n = (root + RNG.randrange(-(2**40), 2**40) | 1) * b // 2**53 + RNG.randrange(2)
        half, x = dec(b, 18), dec(n, 18)
        d, v, e, _ = triple(("-" + x, "-" + half, "0", half, x), x, ("-" + half, half))
        if v > d:
            break
    assert v > d and all(stored_decimal(t, "x") == t for t in (half, x))
    show("4 witness", half_range=half, axial=x, design=d.hex(), settings=v.hex(), correct=e.hex())
    show("4 effect", **ask(composite(half, x), x))
    near = dec(int(Q(x) * 10**18) + 10**9, 18)
    show("4 control", axial=near, **ask(composite(half, near), near))
    show("4 control", axial="1.414", **ask(composite("1", "1.414"), "1.414"))
    return half, x


def coalesce():
    for lv in (("0", "0.000000000000000001", "1"), ("0", "0.00000000000001", "1"),
               ("30", "30.000000000000001", "37"), ("30", "30.0001", "37")):
        _, codes = coding_of(lv)
        show("5 levels", levels=lv, codes=[codes[t] for t in lv], coalesced=codes[lv[0]] == codes[lv[1]])
    # Distinct settings differ by >= 1/B, so a grid with B < 2^52 can never coalesce in [-2, 2].
    order = boxes = 0
    for _ in range(20_000):
        half = RNG.randrange(10**11, 10**20)
        coding, _ = coding_of((dec(-half, 18), dec(half, 18)))
        a = RNG.randrange(-half, half)
        w = RNG.choice((1, 2, 5, 10, 1000))
        text = [dec(a + s, 18) for s in (-w, 0, w)]
        lo, mid, hi = (coded_value(coding, Decimal(t)) for t in text)
        assert lo <= mid <= hi
        order += 1
        if lo == hi:
            boxes += 1
            deep = coded_value(coding, (Decimal(text[0]) * 7 + Decimal(text[2])) / 8)
            assert deep == lo, "a constant-code box holds one code"
    show("5 monotone", triples=order, constant_boxes=boxes, violations=0)
    # A midpoint with double rounding splits decimals that share E, or joins ones that do not.
    half = 3 * 10**18
    coding, _ = coding_of(("-3", "3"))
    v = float(Q(1, 3))
    mid = (Q(v) + Q(math.nextafter(v, 1))) / 2 * 3
    k = mid.numerator * 10**40 // mid.denominator
    app = [coded_value(coding, Decimal(dec(k + j * 10**9, 40))) for j in (-2, 0, 1, 3)]
    right = [nearest(exact(coding, dec(k + j * 10**9, 40))) for j in (-2, 0, 1, 3)]
    show("5 around midpoint", app=[ulps(t, v) for t in app], correct=[ulps(t, v) for t in right])


def round_trip():
    for lo, hi in (("32", "42"), ("0", "500"), ("-1", "1"), ("0.123456789012345", "0.987654321098765")):
        coding, _ = coding_of((lo, hi))
        out = {}
        for power in (0, -6, -9, -12, -15, -17):
            changed, worst = 0, 0.0
            for _ in range(3000):
                c = RNG.uniform(-1, 1) * 10.0**power
                back = coded_value(coding, natural_value(coding, c))
                changed += back != c
                worst = max(worst, abs(back - c))
            out[f"1e{power}"] = f"{changed}/3000 max {worst:.1g}"
        show("6 round trip", range=(lo, hi), **out)


def planner_paths():
    for lo, hi in (("6.5", "7.5"), ("1000000000.000000000000000001", "1000000000.000000000000000004"),
                   ("12345678901234567890.000000000000000001", "12345678901234567890.000000000000000003")):
        axis = PlannerFactor(factor_id=uuid4(), low=lo, high=hi)
        codes = [planner.coded_value(axis, Decimal(t)) for t in (lo, hi)]
        show("7 planner endpoints", low=lo, high=hi, planner=codes,
             effects=[*coding_of((lo, hi))[1].values()],
             middle_exact=Q(planner.middle(axis)) == (Q(lo) + Q(hi)) / 2)
    axis = PlannerFactor(factor_id=uuid4(), low="0", high="1000000000000", step="0.000000000000000001")
    try:
        show("7 planner grid", allowed=planner.allowed(axis, Decimal("500000000000")))
    except ArithmeticError as exc:
        show("7 planner grid", low=0, high="1e12", step="1e-18", raised=type(exc).__name__)


def remedies(short):
    def odd(a, b):
        with localcontext(rounding=ROUND_05UP):
            return float(Decimal(a) / Decimal(b))

    def wide(a, b, digits=60):
        with localcontext(prec=digits):
            return float(Decimal(a) / Decimal(b))

    b0, a0 = (int(Q(t) * 10**9) for t in (short[2], short[1]))
    near = [(a0, b0), (-a0, b0)]
    while len(near) < 4000:  # a * 2^54 = +-1 mod b puts a/b at the least possible midpoint distance
        b = RNG.randrange(2 * 10**12, 10**19) | 1
        a = pow(2**54 % b, -1, b)
        near.append((max(a, b - a), b))
    ties = [(RNG.randrange(2**53 + 1, 2**54, 2), 2**54) for _ in range(1000)]
    # Settings accept 343 places: a midpoint of x/3 moved by one unit in place 70.
    long = [(Q(3 * m, 2**54) + Q(s, 10**70), 3) for m, _ in ties[:500] for s in (-1, 1)]
    for name, group in (("nearest", near), ("exact ties", ties), ("70 places", long)):
        truth = [nearest(Q(a) / b) for a, b in group]
        group = [(Decimal(a) if isinstance(a, int) else Decimal(dec(int(a * 10**70), 70)), b)
                 for a, b in group]
        wrong = {label: sum(f(a, b) != t for (a, b), t in zip(group, truth, strict=True))
                 for label, f in (("today", lambda a, b: float(a / Decimal(b))),
                                  ("ROUND_05UP", odd), ("prec60", wide),
                                  ("Fraction", lambda a, b: remedy(a, 0, b)))}
        show("8 wrong", group=name, n=len(group), **wrong)
        assert wrong["Fraction"] == 0
    half, x = "0.018014398509481984", "0.011258999068426241"
    d, v, e, _ = triple(("-" + half, x, half), x)
    show("8 tie levels", half_range=half, x=x, app=v.hex(), correct=e.hex(), wrong=d == v != e)
    coding, _ = coding_of(("-1", "1"))
    for text in ("1e400", "-0", "1e-400"):
        try:
            new = remedy(Decimal(text), coding.center, coding.half_range)
        except OverflowError as exc:
            new = type(exc).__name__
        show("8 boundary", x=text, today=coded_value(coding, Decimal(text)), fraction=new)
    for places in (3, 70, 343):
        x = Decimal("0." + "3" * places)
        cost = [min(timeit.repeat(lambda f=f: f(x), number=2000, repeat=5)) / 2000 * 1e6 for f in (
            lambda t: coded_value(coding, t), lambda t: remedy(t, coding.center, coding.half_range))]
        show("8 cost", places=places, today_us=f"{cost[0]:.2f}", fraction_us=f"{cost[1]:.2f}")


def patched(half, x):
    """Rerun the failing composite with both paths sharing the exact rule."""
    old = design._numeric_codes

    def codes(levels, basis=None):
        center, width, _ = old(levels, basis)
        return center, width, {t: remedy(Decimal(t), center, width) for t in levels}

    def one(coding, natural):
        return remedy(natural, coding.center, coding.half_range)

    with (mock.patch.object(design, "_numeric_codes", codes),
          mock.patch.object(equipment, "coded_value", one),
          mock.patch.object(optimum, "coded_value", one),
          mock.patch.dict(globals(), coded_value=one)):
        show("9 patched", axial=x, **ask(composite(half, x), x))


if __name__ == "__main__":
    capture()
    witness = shortest()
    realistic()
    axial = two_codes()
    coalesce()
    round_trip()
    planner_paths()
    remedies(witness)
    patched(*axial)
