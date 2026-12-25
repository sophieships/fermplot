"""Can mixed._support mislabel support on any sheet the mixed catalog can build?

python mixed_support.py COMMAND
    planner CPU_S SEED    compare_designs() labels against exact rational labels
    control CPU_S         the same with deliberately wrong _support variants
    conditioning          condition number bound for every design after a loss
    margin CPU_S Q...     distance of leverage ratios from the limit by replicate counts
    stress                _support() on collinear rows that no catalog request can produce
Join commands with +.

Contract: hidden_extrapolation when h > h_max (1 + 10^-9), h = x (X'X)^- x', h_max on retained rows.
Legal codes are exactly -1, 0 and 1, so every legal X'X is an integer matrix.
The oracle rebuilds each sheet from its public settings with one indicator column per label, not
the shipped treatment coding, and eliminates in integers. Leverage does not depend on that choice.
"""

import math
import os
import random
import sys
from collections import Counter
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from itertools import combinations, product
from time import process_time as cpu
from uuid import UUID

import numpy as np

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://unused:unused@127.0.0.1:1/unused")
from app.schemas.design_planner import PlannerRequest
from app.services.design_planner import mixed
from app.services.design_planner.metrics import Precision
from app.services.design_planner.preview import compare_designs

LIMIT, INF, HIDDEN = 1 + F(1, 10**9), math.inf, "hidden_extrapolation"
AXES, CAT = [UUID(int=i) for i in range(1, 5)], UUID(int=9)
LABELS = ["10", "01", "1", "b", "A", "1.0"]
BIG = "99999999999999999999.999999999999999999"
RANGES = [
    ("-1", "1"), ("0.1", "0.7"), ("0", "0.000000000000000002"), ("-" + BIG, BIG),
    (BIG[:-1] + "7", BIG), ("-99999999999999999999", "0.000000000000000002"),
]
MODELS = ("main_effects", "two_factor_interactions", "full_quadratic")
SHIPPED = mixed._support


def leverages(rows, weights, queries):
    """Fraction-free elimination of [X'WX | queries']. h is None off the row space."""
    z, x = np.array(rows, dtype=object), np.array(queries, dtype=object)
    p = z.shape[1]
    a = np.hstack([(z.T * np.array(weights, dtype=object)) @ z, x.T])
    previous, rank = 1, 0
    h, ok = [F(0)] * len(x), [True] * len(x)
    for k in range(p):
        pivot = a[k, k]
        tail = a[k, p:]
        if pivot == 0:  # X'X is semidefinite, so its whole remaining row is zero here.
            assert not any(a[k, k:p])
            ok = [good and value == 0 for good, value in zip(ok, tail)]
            continue
        assert pivot > 0
        h = [old + F(int(v) ** 2, int(previous * pivot)) for old, v in zip(h, tail)]
        a[k + 1:, k + 1:] = (pivot * a[k + 1:, k + 1:]
                             - np.outer(a[k + 1:, k], a[k, k + 1:])) // previous
        previous, rank = pivot, rank + 1
    return rank, [value if good else None for value, good in zip(h, ok)]


def features(codes, label, count, model, selected):
    """Label indicators, axes, products. selected is None or a pair with -1 for the label."""
    q, one = len(codes), [int(label == i) for i in range(count)]
    pairs = [] if model == "main_effects" else (
        [selected] if selected else list(combinations([*range(q), -1], 2)))
    row = one + list(codes)
    for i, j in pairs:
        row += [codes[i] * v for v in one[1:]] if j == -1 else [codes[i] * codes[j]]
    return row + ([c * c for c in codes] if model == "full_quadratic" else [])


def random_request(rng):
    q, count = rng.choice([1, 1, 2, 2, 3, 4]), rng.randint(2, 6)
    model = rng.choice(MODELS)
    labels = rng.sample(LABELS, count)
    ids = [*AXES[:q], CAT]
    selected = rng.sample(ids, 2) if model == MODELS[1] and rng.random() < 0.5 else []
    terms = [[i] for i in ids]
    if model != MODELS[0]:
        terms += [selected] if selected else [list(t) for t in combinations(ids, 2)]
    if model == MODELS[2]:
        terms += [[i, i] for i in ids[:-1]]
    term = rng.choice(terms)
    centers = rng.choice([0, 1, 1, 2, count - 1, count, count + 1, rng.randint(0, 40)])
    treatments = len(rng.choice([*layouts(q)])[1]) * count
    treatments += rng.choice([0, 0, 1, 2, rng.randint(0, 80)])
    if model == MODELS[2] and q == 1:
        centers = max(centers, 1)
    if treatments + centers > 128:
        return None
    return PlannerRequest.model_validate({
        "factors": [{"factor_id": a, "low": lo, "high": hi}
                    for a, (lo, hi) in zip(ids[:-1], rng.choices(RANGES, k=q))],
        "categorical": {"factor_id": CAT, "levels": labels,
                        "pair": rng.sample(labels, 2) if CAT in term else None},
        "term": term, "model": model, "interaction_factor_ids": selected, "noise": 1.0,
        "contrast_size": 1.0, "capacity": 128, "count": treatments + centers, "centers": centers,
    })


def oracle_cases(request, sheet, rng, cap):
    ids, labels = [a.factor_id for a in request.factors], request.categorical.levels
    pair = [ids.index(i) if i in ids else -1 for i in request.interaction_factor_ids]
    selected = tuple(sorted(pair, key=lambda i: i % 9)) if pair else None

    def code(axis, text):
        low, high, value = F(axis.low), F(axis.high), F(text)
        return {-1: -1, 0: 0, 1: 1}[(2 * value - low - high) / (high - low)]

    def row(codes, label):
        return features(codes, labels.index(label), len(labels), request.model, selected)

    def cell(settings):
        return row([code(a, settings[a.factor_id]) for a in request.factors], settings[CAT])

    counts = Counter(tuple(cell(run.settings)) for run in sheet.runs)
    cells, weights = [list(c) for c in counts], list(counts.values())
    m = sheet.mixed
    target = [row([p.codes[i] for i in ids], p.level) for p in m.target_points]
    assert len(m.losses) == len(cells)
    jobs = [("intact", m.intact, 0, 0, [])]
    for loss in rng.sample(m.losses, min(cap, len(m.losses))):
        gone = cells.index(cell(loss.settings))
        assert weights[gone] == loss.replicates
        jobs += [("all_runs", loss.all_runs, gone, loss.replicates,
                  [loss.support_after_all_runs_lost]), ("one_run", loss.one_run, gone, 1, [])]
    for kind, public, gone, size, removed in jobs:
        left = [(c, w - size * (i == gone)) for i, (c, w) in enumerate(zip(cells, weights))]
        rows, counts = zip(*[(c, w) for c, w in left if w])
        queries, shown = target + [cells[gone]] * len(removed), public.target_support + removed
        rank, h = leverages(rows, counts, [*rows, *queries])
        top = max(h[: len(rows)])
        for got, row_, value in zip(shown, queries, h[len(rows):], strict=True):
            want = ("not_estimable" if value is None else HIDDEN if value > top * LIMIT
                    else "tested" if row_ in rows else "untested")
            yield kind, got, public.rank, want, value and value / top - 1, rank


class Recorder:
    """Run the shipped _support and record its binary64 inputs."""

    def __init__(self):
        self.calls, self.kappa, self.zero, self.live = 0, 0.0, 0.0, INF
        self.error, self.entries = 0.0, set()

    def __call__(self, fit, matrix, points):
        self.calls += 1
        self.entries |= set(np.unique(matrix)) | set(np.unique(points))
        s = np.linalg.svd(matrix, full_matrices=False)[1]
        cutoff = s.max() * max(matrix.shape) * np.finfo(float).eps
        self.kappa = max(self.kappa, s[0] / s[fit.rank - 1])
        self.live = min(self.live, s[fit.rank - 1] / cutoff)
        if fit.rank < len(s):
            self.zero = max(self.zero, s[fit.rank] / cutoff)
        if self.calls % 41 == 0 and matrix.shape[1] <= 20:  # Exact check of the raw leverages.
            shown, n = points[fit.estimable(points)], len(matrix)
            both = np.vstack([matrix, shown]).astype(int).tolist()
            exact = leverages(both[:n], [1] * n, both)[1]
            value = [np.sum(fit.fitted_space**2, axis=1).max(),
                     *np.sum((shown @ fit.weights) ** 2, axis=1)]
            for h, true in zip(value, [max(exact[:n]), *exact[n:]], strict=True):
                self.error = max(self.error, abs(float(F(float(h)) / true - 1)))
        return SHIPPED(fit, matrix, points)


def compare(budget, seed, support, cap=6):
    rng, start = random.Random(f"mixed/{seed}"), cpu()
    wrong, seen = Counter(), Counter()
    ranks = requests = sheets = ties = 0
    nearest, example = INF, None
    mixed._support = support
    try:
        while cpu() - start < budget:
            request = random_request(rng)
            if request is None:
                continue
            requests += 1
            for sheet in compare_designs(request, "v1").proposals:
                sheets += 1
                for kind, got, shown, want, excess, rank in oracle_cases(request, sheet, rng, cap):
                    ranks += shown != rank
                    seen[kind, want] += 1
                    if got != want:
                        wrong[want, got] += 1
                        example = example or (sheet.key, request.model, kind, want, got, excess)
                    if excess is not None and want != "tested":
                        ties += excess == 0
                        nearest = min(nearest, abs(float(excess)) or INF)
    finally:
        mixed._support = SHIPPED
    return dict(requests=requests, sheets=sheets, points=sum(seen.values()), seen=dict(seen),
                wrong=dict(wrong), wrong_ranks=ranks, untested_exact_ties=ties,
                least_other_excess=nearest, first_wrong=example)


def planner(budget, seed):
    spy = Recorder()
    result = compare(float(budget), seed, spy)
    for key, value in result.items():
        print(f"  {key}: {value}")
    print(f"  calls {spy.calls}, entries {sorted(map(float, spy.entries))}, largest kappa "
          f"{spy.kappa:.4g}, leverage error {spy.error:.3g}, singular value / rank cutoff: "
          f"least kept {spy.live:.3g}, largest dropped {spy.zero:.3g}")
    assert not result["wrong"] and not result["wrong_ranks"]
    assert spy.entries <= {-1.0, 0.0, 1.0}


# Wrong variants that the comparison must detect
def variant(slack, dtype, estimability=True):
    def support(fit, matrix, points):
        u, s, v = np.linalg.svd(matrix.astype(dtype), full_matrices=False)
        weights = v[: fit.rank].T / s[: fit.rank]
        top = np.sum(u[:, : fit.rank] ** 2, axis=1).max()
        h = np.sum((points.astype(dtype) @ weights) ** 2, axis=1)
        good = fit.estimable(points) | (not estimability)
        return ["not_estimable" if not ok else HIDDEN if value > top * (1 + slack)
                else "tested" if np.any(np.all(matrix == row, axis=1)) else "untested"
                for row, ok, value in zip(points, good, h)]
    return support


def control(budget):
    for name, support, fails in (
        ("same rule", variant(1e-9, float), False),
        ("no slack", variant(0.0, float), True),
        ("single precision", variant(1e-9, np.float32), True),
        ("no estimability check", variant(1e-9, float, False), True),
    ):
        result = compare(float(budget), 1, support, cap=4)
        print(name, *(result[key] for key in ("points", "wrong", "first_wrong")))
        assert bool(result["wrong"]) == fails


def layouts(q):
    corners = list(product((-1, 1), repeat=q))
    yield "corners", corners
    if q > 1:
        axis = [tuple(int(i == j) for j in range(q)) for i in range(q)]
        yield "ccd", corners + axis + [tuple(-v for v in a) for a in axis]
    if q == 3:
        yield "bb", [r for r in product((-1, 0, 1), repeat=3) if r.count(0) == 1]


def families(q, count):
    for key, base in layouts(q):
        for model in MODELS:
            if model == MODELS[2] and key == "corners" and q > 1:
                continue
            pairs = [None]
            if model == MODELS[1]:
                pairs += list(combinations([*range(q), -1], 2))
            least = int(key == "bb" or (model == MODELS[2] and q == 1))
            for selected in pairs:
                yield key, base, model, selected, least


def conditioning():
    """kappa(X)^2 <= trace(X'X) / smallest nonzero eigenvalue, and replicates only add to X'X.

    So unreplicated settings bound all replicate counts. By sign symmetry one corner stands for all.
    """
    worst, gap, checked = (0,), INF, 0
    for q, count in product(range(1, 5), range(2, 7)):
        for key, base, model, selected, least in families(q, count):
            if len(base) * count + least > 128:
                continue
            for centers, last in product(range(least, count + 1), (False, True)):
                order = list(range(count))[:: -1 if last else 1]
                points = [(b, l) for b in base for l in range(count)]
                points += [((0,) * q, l) for l in range(centers)]
                z = np.array([features(b, order.index(l), count, model, selected)
                              for b, l in points], float)
                z[:, 0] = 1  # Treatment coding with label order[0] as reference, as shipped.
                drop = [i for i, (b, _) in enumerate(points) if 0 in b or b == base[0]]
                g = z.T @ z
                grams = np.concatenate([g[None], g - z[drop, :, None] * z[drop, None, :]])
                values = np.linalg.eigvalsh(grams)
                zero = values < 1e-9
                gap = min(gap, values[~zero].min())
                assert np.abs(values[zero]).max(initial=0) < 1e-12
                bound = math.sqrt(128 * (z**2).sum(axis=1).max() / values[~zero].min())
                checked += len(grams)
                worst = max(worst, (bound, q, count, key, model, str(selected), centers))
    print(f"{checked} retained supports, smallest nonzero eigenvalue of X'X {gap:.4g}")
    print(f"kappa(X) <= {worst[0]:.4g} for every legal retained design, worst at {worst[1:]}")
    print(f"128 eps kappa = {128 * np.finfo(float).eps * worst[0]:.3g} against slack 1e-9")


def allocations(q):
    """Every run and center count for one axis, otherwise a subset of center counts."""
    for count in range(2, 7):
        for _, base, model, selected, least in families(q, count):
            points = [(b, l) for b in base for l in range(count)]
            full, most = len(points), 1 if model == MODELS[0] else 2
            points += [((0,) * q, l) for l in range(count)]
            n = len(points)
            points += [(b, l) for b in product((-1, 0, 1), repeat=q) for l in range(count)
                       if q - b.count(0) <= most and (b, l) not in points]
            z = np.array([features(b, l, count, model, selected) for b, l in points], float)
            plans = [(t, c) for t in range(full, 129) for c in range(least, 129 - t)
                     if q < 2 or c <= count + 1 or c == 128 - t or q < 3 and (t + 3 * c) % 4 < 1]
            for at in range(0, len(plans), 1 + 4096 // n):
                t, c = np.array(plans[at: at + 1 + 4096 // n]).T[:, :, None]
                yield z, n, np.hstack([t // full + (np.arange(full) < t % full),
                                       c // count + (np.arange(count) < c % count)])


def margin(budget, *qs):
    """Binary64 rank-one deletions for all untested target means and removed settings."""
    start, above, below = cpu(), INF, -INF
    total = skipped = ties = losses = 0
    smallest = blocked = INF
    for q in map(int, qs):
        for z, n, w in allocations(q):
            if cpu() - start > float(budget):
                skipped += len(w)
                continue
            total += len(w)
            half = z @ np.linalg.inv((z[:n].T[None] * w[:, None, :]) @ z[:n])
            cross, h = half @ z[:n].T, np.einsum("bij,ij->bi", half, z)
            for kind in range(3):  # Intact, one replicate lost, every replicate lost.
                size = (0 * w, w**0, w)[kind]
                valid = (np.arange(n) + 0 * w == 0, w > 1, w > 0)[kind]
                if not valid.any():
                    continue
                left = 1 - size * h[:, :n]
                lost = left < 1e-9
                smallest = min(smallest, left[valid & ~lost].min(initial=INF))
                losses += int((valid & lost).sum())
                after = h[:, :, None] + cross**2 * (size / np.where(lost, INF, left))[:, None]
                kept = np.zeros(after.shape, bool)
                kept[:, :n] = w[:, :, None] > 0
                if kind == 2:
                    kept[:, np.arange(n), np.arange(n)] = False
                outside = lost[:, None] & (np.abs(cross) > 1e-9)
                valid = valid[:, None]
                blocked = min(blocked, np.abs(cross[outside & valid]).min(initial=INF))
                excess = after / np.where(kept, after, 0).max(axis=1, keepdims=True) - 1
                excess = excess[~kept & ~outside & valid]
                ties += int((np.abs(excess) < 1e-11).sum())
                excess = excess[np.abs(excess) >= 1e-11]
                above = min(above, excess[excess > 0].min(initial=INF))
                below = max(below, excess[excess < 0].max(initial=-INF))
    print(f"{total} allocations, {skipped} skipped by the budget, {losses} rank losses")
    print(f"h / h_max - 1, untested or removed settings: {ties} ties within 1e-11, otherwise "
          f"nearest {below:.6g} and {above:.6g}")
    print(f"smallest nonzero 1 - n h {smallest:.4g}, smallest blocking |x G^-1 c'| {blocked:.4g}")


def stress():
    """Rows 1, A, B with B = 2^k A + e, coded to -1..1. The catalog cannot build them."""
    for k in (0, 4, 8, 12, 16, 20, 24, 28, 32, 36):
        wrong, material, kappa, points = Counter(), 0.0, 0.0, 0
        for i in range(12):
            rng = random.Random(f"stress/{i}")
            rows = [(-4, 0), (4, 0)] + [(rng.randint(-3, 3), rng.randint(-2, 2)) for _ in range(6)]
            x = np.array([[1, a / 4, (2**k * a + e) / 2 ** (k + 2)] for a, e in rows])
            fit = Precision(x)
            if fit.rank < 3:
                continue
            kappa, scale = max(kappa, np.linalg.cond(x)), 2 ** (k + 60)

            def exact(queries):
                ints = [[int(F(float(v)) * scale) for v in r] for r in [*x, *queries]]
                h = leverages(ints[: len(x)], [1] * len(x), ints)[1]
                return max(h[: len(x)]), h[len(x):]

            for a in (-0.625, 0.125, 0.375):
                top, (zero, plus, minus) = exact([[1, a, 0], [1, a, 1], [1, a, -1]])
                qa, qb = (plus + minus) / 2 - zero, (plus - minus) / 2
                for w in (-F(1, 10**8), -F(1, 10**11), F(1, 10**11), F(1, 10**8)):
                    disc = qb * qb - 4 * qa * (zero - top * LIMIT * (1 + w))
                    with localcontext(prec=80):
                        root = F((D(disc.numerator) / D(disc.denominator)).sqrt())
                    query = np.array([[1, a, float((root - qb) / (2 * qa))]])
                    truth = exact(query)[1][0] / (top * LIMIT) - 1
                    if abs(truth) < F(1, 10**12):
                        continue
                    points += 1
                    [label] = SHIPPED(fit, x, query)
                    if (label == HIDDEN) != (truth > 0):
                        wrong["excess" if truth > 0 else "inside", label] += 1
                        material = max(material, abs(float(truth)))
        print(f"k {k} kappa {kappa:.3g}: {points} points, wrong {dict(wrong)}, "
              f"farthest from limit {material:.3g}")


if __name__ == "__main__":
    for text in " ".join(sys.argv[1:]).split("+"):
        name, *rest = text.split()
        began = cpu()
        print(f"== {text.strip()}")
        dict(planner=planner, control=control, conditioning=conditioning, margin=margin,
             stress=stress)[name](*rest)
        print(f"   {cpu() - began:.1f} CPU s", flush=True)
