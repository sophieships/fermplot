"""Exact rational residual audit of the shipped Effects fit and its pure-error check.

python residual_oracle.py [controls|erase|decimal|rss|cancel|weak ...]   default: all sections

The oracle shares no code with the shipped fit. It takes the recorded levels as rationals,
spans the model with 1, block indicators and the raw levels, and projects by Gram-Schmidt in
Fractions. Each response is read twice: "binary" is the exact value of the stored binary64
number, "decimal" is its shortest round-trip decimal. A verdict is
    (RSS is zero, pure-error reason, lack of fit resolved at 0.05).
Studies use fit_study_effects, main effects, raw scale.
"""

import math
import random
import sys
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction as F

import numpy as np
from app.services.effects.fit import Scale, StudyEffects, StudyUnit, fit_study_effects
from scipy import stats

EPS = 2.0**-52
READ = {"binary": F, "decimal": lambda v: F(str(v))}


# Oracle
def dot(u, v) -> F:
    return sum((a * b for a, b in zip(u, v, strict=True) if a and b), F(0))


def project(columns, y) -> tuple[int, F]:
    """Return the rank of the columns and the squared distance from y to their span."""
    basis = []

    def reduce(v):
        for b, bb in basis:
            if t := dot(v, b) / bb:
                v = [p - t * q for p, q in zip(v, b, strict=True)]
        return v

    for column in columns:
        if any(c := reduce(column)):
            basis.append((c, dot(c, c)))
    r = reduce(y)
    assert not any(dot(r, c) for c in columns)
    return len(basis), dot(r, r)


def indicators(labels) -> list:
    return [[F(v == label) for v in labels] for label in sorted(set(labels))]


def oracle(rows, reading="binary", x=None) -> dict:
    """rows: (block, levels, value). x optionally replaces the rational model columns."""
    blocks, points, values = zip(*rows, strict=True)
    y = [READ[reading](v) for v in values]
    by_block = indicators(blocks)
    model = [[F(1)] * len(y), *by_block, *([F(p[i]) for p in points] for i in range(len(points[0])))]
    if x is not None:
        model = [[F(v) for v in column] for column in x.T.tolist()]
    rank, rss = project(model, y)
    pure_rank, pure = project(indicators(points) + by_block, y)
    pure_df = len(y) - pure_rank
    out = {"rss": rss, "pe": pure, "df": len(y) - rank, "pe_df": pure_df, "f": None, "p": None}
    reason = "zero_pure_error" if not pure else None
    if len(set(points)) == len(points):
        reason = "no_repeated_design_points"
    elif not pure_df:
        reason = "no_pure_error_df"
    lof_df = out["df"] - pure_df
    if reason is None and lof_df:
        out["f"] = (rss - pure) / lof_df / (pure / pure_df)
        out["p"] = float(stats.f.sf(float(out["f"]), lof_df, pure_df))
    out["verdict"] = (not rss, reason, out["p"] is not None and out["p"] < 0.05)
    return out


# Shipped fit
def shipped(rows) -> dict:
    names = [f"x{i}" for i in range(len(rows[0][1]))]
    units = [StudyUnit(f"u{i:04}", b, dict(zip(names, p, strict=True)), [v], True)
             for i, (b, p, v) in enumerate(rows)]
    r = fit_study_effects(units, names, Scale.RAW, test_level=0.05, power=0.8,
                          model="main_effects", declared_numeric=names)
    if not isinstance(r, StudyEffects):
        return {"refused": str(r.reason)}
    for name in names:  # else the model span differs
        assert r.factor_coding[name].kind == "numeric" or len({u.levels[name] for u in units}) == 2
    c, fit = r.fit_checks, r.predictor.fit
    return {"rss": r.residual_sum_of_squares, "pe": c.pure_error.sum_of_squares,
            "f": c.lack_of_fit.f_statistic, "p": c.lack_of_fit.p_value, "x": fit.x,
            "rho": fit._rounding, "fit": fit,
            "d": fit._precision[0] / (1e-12 * np.linalg.norm(fit.r_inv[0])), "floor": fit._response_rounding.floor,
            "verdict": (r.residual_sum_of_squares == 0, c.pure_error.reason,
                        "lack_of_fit_resolved" in r.warnings)}


def within_blocks(rows, y) -> tuple:
    """Return point deviations, their residual on blocks and the block basis's condition."""
    blocks, points, _ = zip(*rows, strict=True)
    z = np.array(indicators(points), float).T
    m = np.column_stack([y, np.array(indicators(blocks), float).T[:, 1:]])
    m = m - z @ ((z.T @ m) / z.sum(axis=0)[:, None])
    r = m[:, 0] - m[:, 1:] @ np.linalg.lstsq(m[:, 1:], m[:, 0], rcond=None)[0]
    return m[:, 0], r, float(np.linalg.cond(m[:, 1:]))


def alternative(rows, s) -> tuple:
    """Verdict if pure error used 1e-12 and the decimal check that the contract gives RSS."""
    y = np.array([r[2] for r in rows])
    within, r, condition = within_blocks(rows, y - y[0])
    change = np.array([float(D(str(v)) - D.from_float(v)) for v in y.tolist()])
    limit = max(s["floor"], max(1e-12, EPS * condition) * np.linalg.norm(within))
    zero = np.linalg.norm(r) <= limit
    if 0 < np.linalg.norm(change) <= np.diff(np.unique(y)).min() / 4:
        zero |= np.linalg.norm(r + within_blocks(rows, change)[1]) <= limit
    pure = 0.0 if zero else float(r @ r)
    pure_df = oracle(rows)["pe_df"]
    f = 0.0 if zero else max(0.0, s["rss"] - pure) / (pure / pure_df)  # lack of fit has 1 df
    return s["rss"] == 0, "zero_pure_error" if zero else None, bool(stats.f.sf(f, 1, pure_df) < 0.05)


def show(v) -> str:
    rss0, reason, resolved = v
    return f"RSS{'=0' if rss0 else '>0'} {reason or 'PE>0'}{' LOF-RESOLVED' if resolved else ''}"


# Studies. Readings are offset + k * step, formed in decimal and then stored as binary64.
def study(cells, offset="0", step="1") -> list:
    return [(b, p, float(D(offset) + D(k) * D(step))) for b, p, k in cells]


def two_by_two(shift, interaction, noise=(0,) * 8) -> list:
    """A complete 2 x 2 factorial run once in each of two blocks: df 4 = pure 3 + lack 1."""
    return [(f"d{b}", (str(a), str(c)), shift * b + 4 * a + 7 * c + interaction * a * c
             + noise[4 * b + 2 * a + c]) for b in (0, 1) for a in (0, 1) for c in (0, 1)]


def collinear(gap, shift, lack, noise, slope=1) -> list:
    """Four points, x1 = x0 except for a gap at one point, once in each of two blocks."""
    second = ["0", format(1 + D(gap), "f"), "2", "3"]
    return [(f"d{b}", (str(i), second[i]), shift * b + slope * i + lack * (i == 3)
             + noise[4 * b + i]) for b in (0, 1) for i in range(4)]


NOISE = (1, -2, 0, 3, -1, 2, 2, -3)


def close(a: float, b: F, rel=1e-9) -> bool:
    return abs(F(a) - b) <= F(rel) * abs(b)


def controls() -> None:
    """Fixed cases where the shipped values and verdicts must equal the exact ones."""
    # By hand: 5 - x^2 +- 1 at -1, 0, 1 with a line. Means 4, 5, 4, so LOF = 2(1+4+1)/9.
    hand = [(None, (str(x),), 5 - x * x + s) for x in (-1, 0, 1) for s in (-1, 1)]
    points, y = [p for _, p, _ in hand], [F(v) for *_, v in hand]
    assert project([[F(1)] * 6, [F(p[0]) for p in points]], y) == (2, F(22, 3))
    assert project(indicators(points), y) == (3, F(6))
    checked = 0
    for name, cells in {
        "2x2 noise": two_by_two(3, 2, NOISE), "2x2 lack of fit": two_by_two(3, 40, NOISE),
        "2x2 large shift": two_by_two(10**6, 40, NOISE),
        "collinear 1e-3": collinear("1e-3", 5, 40, NOISE),
        "collinear 1e-6": collinear("1e-6", 5, 40, NOISE),
        "collinear 1e-9, no shift": collinear("1e-9", 0, 40, NOISE),
    }.items():
        verdicts = set()
        for offset in (0, 2**20, -(2**20), 2**40):
            for scale in (1, F(1, 1024), 2**30):
                rows = [(b, p, float(F(k) * scale + offset)) for b, p, k in cells]
                if any(F(v) != F(k) * scale + offset for (*_, v), (*_, k) in zip(rows, cells)):
                    continue  # the readings themselves would change
                e, s = oracle(rows), shipped(rows)
                assert e["verdict"] == s["verdict"], (name, offset, scale)
                assert close(s["pe"], e["pe"]) and close(s["rss"], e["rss"]), (name, offset)
                assert close(s["f"], e["f"], 1e-6), (name, offset, s["f"], float(e["f"]))
                verdicts.add(e["verdict"])
                checked += 1
        assert len(verdicts) == 1
        print(f"  {name}: {show(*verdicts)}")
    ulp = [(None, (str(i // 2),), v) for i, v in enumerate((1e3, math.nextafter(1e3, 2e3), 7.5, 7.5))]
    e, s = oracle(ulp), shipped(ulp)
    assert e["verdict"] == s["verdict"] == (False, None, False)
    assert close(s["rss"], e["rss"]) and close(s["pe"], e["pe"])
    print("  one-ulp replicate difference, unblocked: RSS and PE equal the oracle")
    print(f"controls: {checked} translated and scaled fits equal the oracle (rel 1e-9; F 1e-6)")


def erase() -> None:
    """Pure error against a block shift, on admitted designs of growing condition number."""
    print("  gap    rho      |PE|/|within|  exact F, p            shipped / exact PE rel. error"
          " without threshold")
    lost = 0
    for gap in ("1e-3", "1e-6", "1e-7", "1e-8", "1e-9", "1e-10", "1e-11", "1e-12", "1e-13"):
        for shift in (100 * 10**5, 0):
            rows = study(collinear(gap, shift, 1000, NOISE, 10**5), "5", "0.00001")
            s = shipped(rows)
            if "refused" in s:
                print(f"  {gap:6} refused: {s['refused']}")
                break
            e, d, xb = oracle(rows), oracle(rows, "decimal"), oracle(rows, x=s["x"])
            assert e["verdict"] == d["verdict"] == xb["verdict"]
            points = indicators([p for _, p, _ in rows])
            within = project(points, [F(v) for *_, v in rows])[1]
            ratio = math.sqrt(e["pe"] / within)
            r = within_blocks(rows, np.array([v for *_, v in rows]) - rows[0][2])[1]
            relative = abs(float(r @ r) / float(e["pe"]) - 1)
            assert alternative(rows, s) == e["verdict"]
            differs = s["verdict"] != e["verdict"]
            assert (s["pe"] == 0) == (ratio <= s["rho"]) == differs, (gap, shift)
            lost += differs
            print(f"  {gap:6} {s['rho']:.1e}  {ratio:.1e}  F={float(e['f']):.4g} p={e['p']:.1e}  "
                  f"shift {shift / 1e5:g}: {'DIFFERS ' + show(s['verdict']) if differs else 'same'}"
                  f"; {relative:.0e}")
    # The largest design noise the 1e-12 rank rule lets this threshold remove.
    # At a well-conditioned design the same rule needs a ratio of 1e-12.
    for digits in (11, 12, 13):
        rows = study(two_by_two(10**digits, 40, NOISE))
        s, e = shipped(rows), oracle(rows)
        print(f"  2x2 integers, shift 1e{digits}, noise 1: exact {show(e['verdict'])}; "
              f"shipped {show(s['verdict'])}")
    # Exact zeros show the projection noise that the threshold has to cover.
    for name, blocks in {"2 blocks": (0, 1), "5 unequal blocks": (0, 1, 1, 2, 3, 3, 3, 4)}.items():
        rng, noise, condition = random.Random(5), 0.0, 0.0
        for _ in range(40):
            jump, base = [rng.randint(0, 10**8) for _ in range(5)], [rng.randint(0, 99) for _ in range(4)]
            rows = [(f"d{b}", (str(i),), float(base[i] + jump[b])) for j, b in enumerate(blocks)
                    for i in range(4) if len(blocks) == 2 or (i + j) % 3]
            assert not oracle(rows)["pe"]
            w, r, c = within_blocks(rows, np.array([v for *_, v in rows]) - rows[0][2])
            noise = max(noise, np.linalg.norm(r) / np.linalg.norm(w))
            condition = max(condition, c)
        print(f"  true PE = 0, {name}: noise / |within| <= {noise:.0e}, block condition {condition:.1f}")
    print(f"erase: {lost} verdicts lost pure error; none without the block shift")


def decimal() -> None:
    """Blocks that add exactly in the recorded decimals."""
    for interaction in (2, 0):
        for offset in ("0", "10", "100", "1000", "5000", "10000", "100000", "1000000", "1e9"):
            rows = study(two_by_two(3, interaction), offset, "0.1")
            s, b, d = shipped(rows), oracle(rows), oracle(rows, "decimal")
            print(f"  offset {offset:>7} interaction {interaction / 10}: decimal "
                  f"{show(d['verdict'])}; binary {show(b['verdict'])}; shipped "
                  f"{show(s['verdict'])} PE={s['pe']:.1e} F={s['f'] and format(s['f'], '.2g')}"
                  f"{'  DIFFERS' if s['verdict'] != d['verdict'] else ''}")
            assert alternative(rows, s) == d["verdict"]
    # Two of four points repeat in a second block: pure error has one degree of freedom.
    for offset, step in (("50", "0.1"), ("1500", "0.1"), ("5000", "0.1"), ("25000", "0.1"),
                         ("5000", "1")):
        rng, tally, runs = random.Random(1224), Counter(), 300
        for _ in range(runs):
            cells = [c for c in two_by_two(4, 0) if c[0] == "d0" or c[1][0] == c[1][1]]
            rows = study([(b, p, k + round(rng.gauss(0, 1.5))) for b, p, k in cells], offset, step)
            s, d = shipped(rows), oracle(rows, "decimal")
            tally["decimal PE = 0"] += d["verdict"][1] == "zero_pure_error"
            tally["verdict differs"] += s["verdict"] != d["verdict"]
            tally["lack of fit only shipped"] += s["verdict"][2] and not d["verdict"][2]
            tally["RSS = 0 but PE > 0"] += s["rss"] == 0 < s["pe"]
            tally["differs with decimal rule on PE"] += alternative(rows, s) != d["verdict"]
        print(f"  {runs} random, near {offset} in steps of {step}: {dict(tally)}")


def rss() -> None:
    """Departures of a few steps from an exact fit without a weak-direction signal."""
    for name, cells in {"2x2": two_by_two(3, 0), **{
            f"collinear {g}": collinear(g, 3, 0, (0,) * 8) for g in ("1e-3", "1e-9", "1e-11")}}.items():
        worst, erased, kept, invented = (0.0, None), 0, 0, 0
        for power in (0, 10, 20, 30, 40, 48):
            for unit in range(8):
                for steps in (0, 1, 2, 3, 4, 8, 64):
                    rows = [(b, p, float(k + 2**power)) for b, p, k in cells]
                    b, p, v = rows[unit]
                    rows[unit] = b, p, v + steps * math.ulp(max(r[2] for r in rows))
                    s, e = shipped(rows), oracle(rows)
                    invented += not e["rss"] and s["rss"] > 0
                    if e["rss"] and not s["rss"]:
                        y = [F(r[2]) for r in rows]
                        centered = math.sqrt(sum((v - sum(y) / 8) ** 2 for v in y))
                        size = math.sqrt(e["rss"])
                        assert size <= 1.01 * s["floor"], (name, power, steps)
                        worst = max(worst, (size / centered / EPS, f"2^{power} + {steps} ulp"))
                        erased += 1
                    elif e["rss"]:
                        kept += 1
        print(f"  {name}: kept {kept}, erased {erased}, invented {invented}; largest erased "
              f"residual / (eps |z - mean|) = {worst[0]:.2f} at {worst[1]}")
    for tiny in (1e-20, 1e-24, 1e-26, 1e-27, 1e-28, 1e-29, 1e-30, 1e-34):
        rows = [(None, ("0",), 0.7)] * 3 + [(None, ("1",), tiny), (None, ("1",), 3 * tiny)]
        s, e = shipped(rows), oracle(rows)
        print(f"  replicates {tiny:.0e} and {3 * tiny:.0e} beside 0.7: exact RSS "
              f"{float(e['rss']):.1e}, shipped RSS {s['rss']:.1e}, shipped PE {s['pe']:.1e}")


def cancel() -> None:
    """RSS - PE next to the 0.05 critical value, and for a small lack of fit."""
    def factorial(scale, copies):
        rng = random.Random(7)
        noise = [rng.randint(-scale, scale) for _ in range(4 * copies)]
        return lambda t: [(None, (str(j // 2), str(j % 2)), float(noise[4 * i + j] + t * (j == 3)))
                          for i in range(copies) for j in range(4)]

    def near(gap, scale):
        rng = random.Random(11)
        noise = [rng.randint(-scale, scale) for _ in range(8)]
        return lambda t: [(b, p, float(k)) for b, p, k in collinear(gap, 0, t, noise)]

    families = {"2x2 x 3": factorial(10**12, 3), "2x2 x 50": factorial(10**12, 50),
                "collinear 1e-6": near("1e-6", 10**12), "collinear 1e-9": near("1e-9", 10**12),
                "collinear 1e-11": near("1e-11", 10**12)}
    for name, family in families.items():
        low, high = 0, 10**14
        base = oracle(family(0))["verdict"][2]
        assert not base and oracle(family(high))["verdict"][2]
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (low, middle) if oracle(family(middle))["verdict"][2] else (middle, high)
        worst, flips, tested, furthest = 0.0, 0, 0, 0.0
        for away in (0, *(2**k for k in range(0, 40, 3))):
            for t in (low - away, high + away):
                s, e = shipped(family(t)), oracle(family(t))
                error, tested = abs(float(F(s["f"]) / e["f"] - 1)), tested + 1
                worst = max(worst, error)
                if s["verdict"] != e["verdict"]:
                    flips += 1
                    furthest = max(furthest, abs(e["p"] - 0.05))
        text = f"{flips} flips, all within |p - 0.05| <= {furthest:.0e}" if flips else "no flip"
        print(f"  {name}: {tested} fits beside p = 0.05, {text}; worst F relative error {worst:.0e}")
    rng = random.Random(3)
    half = [rng.randint(-(10**12), 10**12) for _ in range(100)]
    for t in (0, 10**3, 10**6, 10**9, 10**11):  # mirrored noise leaves only t in the cell means
        rows = [(None, (str(j // 2), str(j % 2)), float(sign * half[4 * i + j] + t * (j == 3)))
                for sign in (1, -1) for i in range(25) for j in range(4)]
        s, e = shipped(rows), oracle(rows)
        print(f"  LOF/RSS = {float(1 - e['pe'] / e['rss']):.1e}, pure df 196: F exact "
              f"{float(e['f']):.3g}, shipped {s['f']:.3g}; p {e['p']:.9g}, {s['p']:.9g}")


def second_step(fit) -> float:
    """RSS after one more correction: the exact defect of base + correction, projected."""
    beta = [F(a) + F(b) for a, b in zip(fit._base.tolist(), fit._correction.tolist(), strict=True)]
    d = np.array([float(F(v) - dot(map(F, row), beta))
                  for v, row in zip(fit.y.tolist(), fit.x.tolist(), strict=True)])
    q, _ = np.linalg.qr(fit.x)
    r = d - q @ (q.T @ d)
    return float(r @ r)


def weak() -> None:
    """A signal S in the model span along the weak direction, with a real residual."""
    worst = 0.0
    for gap in ("1e-6", "1e-9", "1e-10", "1e-11"):
        second = ["0", format(1 + D(gap), "f"), format(2 + 2 * D(gap), "f"), "3"]
        for unit in ("1e-6", "1e-8", "1e-9", "1e-10", "1e-11", "1e-12"):
            for size in (0, int(1 / D(unit))):
                rows = study([(f"d{b}", (str(i), second[i]), size * (0, 1, 2, 0)[i]
                               + 40 * (i == 0) + NOISE[4 * b + i])
                              for b in (0, 1) for i in range(4)], "5", unit)
                s, e = shipped(rows), oracle(rows)
                xb = oracle(rows, x=s["x"])
                if not size:
                    assert s["verdict"] == e["verdict"] == (False, None, True), (gap, unit)
                    continue
                norm, more = math.sqrt(xb["rss"]), abs(second_step(s["fit"]) / float(xb["rss"]) - 1)
                worst = max(worst, more)
                print(f"  gap {gap}, unit {unit} S: |r|={norm:.0e} |d|={s['d']:.0e} "
                      f"rho|d|={s['rho'] * s['d']:.0e}; p levels {e['p']:.2g}, codes {xb['p']:.2g}, "
                      f"shipped {s['p']:.2g}; RSS/exact {s['rss'] / float(xb['rss']):.4g}"
                      f"{'  DIFFERS ' + show(s['verdict']) if s['verdict'] != e['verdict'] else ''}")
    print(f"weak: every verdict matches when S = 0; a second correction gives RSS within {worst:.0e}")


if __name__ == "__main__":
    sections = {"controls": controls, "erase": erase, "decimal": decimal, "rss": rss,
                "cancel": cancel, "weak": weak}
    for section in sys.argv[1:] or sections:
        print(f"[{section}]")
        sections[section]()
