"""Check shipped `search_equipment_grid` against an exhaustive reference on rational grids.

tables   the shipped search with tabulated point and box outcomes in place of `_Equipment`
fits     both on in-memory fits. Exact least squares and Sturm sequences judge every center and
         every checked one-factor box. Three-factor boxes are sampled
mutants  source edits that these checks must reject

Name parts to run, or none for all. --emit prints JSON lines: points [setting, status, reported
estimate, reason] in grid order, boxes [point, budget, status, splits, witness] in checking order.
"""

import json
import random
import sys
import types
from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from functools import lru_cache
from itertools import count, product
from math import inf, nextafter, prod, sqrt

from app.services.effects.fit import equipment as shipped
from tests.test_study_effects_equipment import _curve, _limit
from tests.test_study_effects_reference import _fit, _fixture

CAPS = (4096, 32, 128)  # centers, boxes and splits in the contract
GOALS = MAX, _ = [shipped.ResponseObjective(goal) for goal in ("maximize", "minimize")]
CONTACT = 1e-11  # relative slack below which binary64 rounding can decide a verdict
T2 = Q(0), Q(162, 19), Q(722, 39)  # squared 5% t quantiles by number of limits, exact for 2 df


def axis(low, step, n, width=0):
  ends = Q(low), Q(low) + (n - 1) * Q(step), Q(step), Q(width)
  low, high, step, width = (f"{Decimal(v.numerator) / v.denominator:f}" for v in ends)
  return shipped.EquipmentAxis(low=low, high=high, step=step, half_width=width)


# Reference


@lru_cache(4096)
def coordinates(axes, cap):
  """Mixed-radix digits of each index, last factor fastest."""
  axes = [tuple(map(Q, a)) for a in axes]
  sizes = [int((high - low) / step) + 1 for low, high, step in axes]
  points = []
  for index in range(min(prod(sizes), cap)):
    point = []
    for (low, _, step), size in zip(axes[::-1], sizes[::-1]):
      index, digit = divmod(index, size)
      point.append(low + digit * step)
    points.append(tuple(point[::-1]))
  return prod(sizes), points


def expect(total, points, box, sign, caps):
  """points: (status, score) in grid order. box(i, budget) gives (status, splits)."""
  score = {i: sign * s for i, (status, s) in enumerate(points) if status == "pass"}

  def ahead(i, j):
    return score[i] > score[j] or (score[i] == score[j] and i < j)

  rank = {sum(ahead(j, i) for j in score): i for i in score}
  cap, left, trail, known = min(len(score), caps[1]), caps[2], [], {}
  for r in range(cap):
    i, budget = rank[r], caps[2] if r == 0 else left if r + 1 == cap else (left + 1) // 2
    known[i], used = box(i, budget)
    left -= used if r else 0
    trail.append((i, budget, known[i], used))
    if known[i] == "pass":
      break
  passed = [i for i in known if known[i] == "pass"]
  unknown = [i for i in score if known.get(i) not in ("pass", "violation")]

  def winner(robust):
    return next((i for i in robust if not any(ahead(j, i) for j in robust)), None)

  # Whoever wins under some completion of the undecided boxes also wins when it alone passes.
  possible = {winner(passed), *(winner([*passed, i]) for i in unknown)}
  if len(unknown) <= 4:
    subsets = product((0, 1), repeat=len(unknown))
    assert possible == {winner(passed + [i for i, b in zip(unknown, s) if b]) for s in subsets}
  center = "optimal" if score else "infeasible"
  if len(points) < total:
    center = "budget_exhausted"
  elif any(status == "unresolved" for status, _ in points):
    center = "unresolved"
  status = "optimal" if passed else "infeasible"
  if center != "optimal":
    status = center
  elif len(possible) > 1:
    cut = "budget_exhausted" in known.values() or (not passed and len(score) > cap)
    status = "budget_exhausted" if cut else "unresolved"
  bounds = [score[i] for i in possible - {None}] if center == "optimal" else []
  return trail, dict(
    total_points=total,
    evaluated_points=len(points),
    feasible_points=len(score),
    pointwise_status=center,
    pointwise=rank.get(0),
    tolerance=trail[0][2:] if trail else None,
    rejected_example=None if score else 0,
    checked_boxes=len(trail),
    robust_status=status,
    robust=passed[0] if passed else None,
    robust_bound=sign * max(bounds) if bounds else None,
  )


# Shipped search


def natural(point):
  return tuple(map(Q, point["natural"].values()))


def run(module, base, predictor, limits, axes, goal, caps=CAPS):
  saved, points, boxes, inside = module._Equipment, [], [], []

  class Recorder(base or saved):
    def point(self, point):
      r = super().point(point)
      if not inside:
        score = None if r["estimate"] is None else Q(r["estimate"])
        points.append((tuple(map(Q, point)), r["status"], score, r["reason"]))
      return r

    def tolerance(self, center, widths, budget):
      inside.append(1)
      r = super().tolerance(center, widths, budget)
      inside.pop()
      witness = r["counterexample"] and natural(r["counterexample"])
      boxes.append((index(center), budget, r["status"], r["splits"], witness))
      return r

  def index(point):
    return point and next(i for i, p in enumerate(points) if p[0] == natural(point))

  module._Equipment = Recorder
  module._MAX_POINTS, module._MAX_BOXES, module._MAX_SPLITS = caps
  try:
    out = dict(module.search_equipment_grid(predictor, limits, axes, objective=goal))
  finally:
    module._Equipment = saved
  first, bound = out["pointwise"], out["robust_bound"]
  out["tolerance"] = first and (first["tolerance"]["status"], first["tolerance"]["splits"])
  out["pointwise"] = index(first and first["center"])
  out["robust"], out["rejected_example"] = index(out["robust"]), index(out["rejected_example"])
  out["robust_bound"] = None if bound is None else Q(bound)
  names, sign = list(predictor.design.factors), 1 if goal == MAX else -1
  return dict(names=names, axes=axes, sign=sign, caps=caps, points=points, boxes=boxes, published=out)


def agrees(rec, truth=None):
  axes = [rec["axes"][name] for name in rec["names"]]
  total, points = coordinates(tuple((a.low, a.high, a.step) for a in axes), rec["caps"][0])
  scores = [p[1:3] for p in rec["points"]]
  seen = {b[:2]: b[2:4] for b in rec["boxes"]}
  box = truth or (lambda i, budget: seen.get((i, budget), ("missing", 0)))
  trail, want = expect(total, scores, box, rec["sign"], rec["caps"])
  same = trail == [b[:4] for b in rec["boxes"]] and want == rec["published"]
  return same and points == [p[0] for p in rec["points"]]


# Table cells are rejections or (score, box verdict, splits it needs)

REJECT = ["violation", "unresolved"]
BOXES = [("pass", 0), ("violation", 0), ("unresolved", 0), ("pass", 3), ("violation", 2)]


def table(module, predictor, axes, cells, caps, goal):
  def judge(i, budget):
    _, status, used = cells[i]
    return (status, used) if used <= budget else ("budget_exhausted", budget)

  class Table:
    def __init__(self, predictor, limits, block):
      self.names, self.scan = predictor.design.factors, count()

    def point(self, point):
      i = next(self.scan)
      status, score = (cells[i], None) if isinstance(cells[i], str) else ("pass", cells[i][0])
      named = dict(zip(self.names, map(str, point)))
      return dict(natural=named, status=status, estimate=score, reason=None, index=i)

    def tolerance(self, center, widths, budget):
      status, used = judge(center["index"], budget)
      return dict(status=status, splits=used, counterexample=None)

  rec = run(module, Table, predictor, [], axes, goal, caps)
  assert agrees(rec, judge), rec
  return rec


def tables(module, flat, cube, rng, sizes):
  for n in sizes:
    scores, boxes = ((0.0, -0.0, 0.5), BOXES) if n < 4 else ((0.0, 0.5), BOXES[:4])
    cells = REJECT + [(s, *b) for s in scores for b in boxes]
    caps = [CAPS, (2, 2, 4), (3, 2, 4)][: 5 - n]
    for chosen, cap, goal in product(product(cells, repeat=n), caps, GOALS):
      yield table(module, flat, {"A": axis("-0.3", "0.1", n)}, chosen, cap, goal)
  late = [("violation", 9), ("unresolved", 1), ("violation", 70)]
  for n, centers, boxes in [  # the shipped caps at their boundaries
    (32, 32, BOXES[1:2]), (33, 33, BOXES[1:2]), (40, 34, BOXES[1:3]), (60, 40, late),
    (4096, 9, BOXES), (4097, 9, BOXES), (4097, 0, BOXES),
  ]:  # fmt: skip
    cells = ["violation"] * n
    for i in rng.sample(range(min(n, 4096)), centers):
      cells[i] = (rng.randrange(8) / 4, *rng.choice(boxes))
    for goal in GOALS:
      yield table(module, flat, {"A": axis(0, 1, n)}, cells, CAPS, goal)
  for _ in range(200):  # three axes supplied out of design order
    size = {name: rng.randint(1, 4) for name in rng.sample("ABC", 3)}
    axes = {k: axis(Q(rng.randint(-9, 9), 10), Q(rng.randint(1, 9), 40), size[k]) for k in size}
    bad = REJECT[: rng.randint(1, 2)]
    cells = [
      (rng.choice([0.0, -0.0, 0.5]), *rng.choice(BOXES)) if rng.random() < 0.7 else rng.choice(bad)
      for _ in range(prod(size.values()))
    ]
    yield table(module, cube, axes, cells, (rng.choice([7, 4096]), 5, 6), rng.choice(GOALS))


# Exact fits in natural units


def value(p, x):
  return sum(c * x**k for k, c in enumerate(p))


def trim(p):
  while p and p[-1] == 0:
    p = p[:-1]
  return p


def positive(p, a, b):
  """p > 0 throughout [a, b], by a Sturm sequence."""
  p = trim(p)
  if not p or value(p, a) <= 0 or value(p, b) <= 0:
    return False
  chain = [p, [k * c for k, c in enumerate(p)][1:]]
  while chain[-1]:
    r, d = chain[-2:]
    while len(r) >= len(d):
      pad = [Q(0)] * (len(r) - len(d)) + d
      r = [u - r[-1] / d[-1] * v for u, v in zip(r, pad)][:-1]
    chain.append(trim([-c for c in r]))
  signs = [[v > 0 for q in chain[:-1] if (v := value(q, x))] for x in (a, b)]
  left, right = (sum(u != v for u, v in zip(s, s[1:])) for s in signs)
  return left == right


class Exact:
  """Full quadratic least squares from stored levels and responses."""

  def __init__(self, levels, y, lower=None, upper=None):
    x, y = [tuple(map(Q, level)) for level in levels], list(map(Q, y))
    rows = [self.row(p) for p in x]
    n = len(rows[0])
    m = [[sum(r[i] * r[j] for r in rows) for j in range(n)] for i in range(n)]
    m = [r + [Q(i == j) for j in range(n)] for i, r in enumerate(m)]
    for i in range(n):  # the Gram matrix is positive definite, so no pivot vanishes
      pivot = m[i] = [v / m[i][i] for v in m[i]]
      m = [r if r is pivot else [a - r[i] * b for a, b in zip(r, pivot)] for r in m]
    self.cov = [r[n:] for r in m]
    moment = [sum(r[i] * v for r, v in zip(rows, y)) for i in range(n)]
    self.beta = [sum(a * b for a, b in zip(r, moment)) for r in self.cov]
    self.top = max(map(self.leverage, x)) * (1 + Q(1, 10**9))  # the contract's tolerance
    self.range = [(min(a), max(a)) for a in zip(*x)]
    self.limits = [(k, Q(v)) for k, v in ((1, lower), (-1, upper)) if v is not None]
    self.var = sum((v - self.mean(p)) ** 2 for p, v in zip(x, y)) / 2 * T2[len(self.limits)]

  @staticmethod
  def row(p):
    return [Q(1), *p, *(p[i] * p[j] for i in range(len(p)) for j in range(i, len(p)))]

  def mean(self, p):
    return sum(a * b for a, b in zip(self.beta, self.row(p)))

  def leverage(self, p):
    r = self.row(p)
    return sum(a * b * c for a, line in zip(r, self.cov) for b, c in zip(r, line))

  def judge(self, p):
    """Strict verdict, and whether rounding could change it."""
    mean, h = self.mean(p), self.leverage(p)
    var, gaps = self.var * (1 + h), [k * (mean - v) for k, v in self.limits]
    ok = h <= self.top and all(a <= x <= b for x, (a, b) in zip(p, self.range))
    near = any(abs(float(d) - sqrt(var)) <= CONTACT * (1 + abs(mean)) for d in gaps)
    return ok and all(d > 0 and d * d > var for d in gaps), near

  def box(self, a, b):
    """One factor: does every real setting in [a, b] pass?"""
    if not self.range[0][0] <= a <= b <= self.range[0][1]:
      return False
    h = self.square(lambda i, j: self.cov[i][j])
    gaps = [[self.top - h[0], *(-c for c in h[1:])]]
    for k, v in self.limits:
      d = [k * (self.beta[0] - v), k * self.beta[1], k * self.beta[2]]
      if value(d, a) <= 0:
        return False
      both = zip(self.square(lambda i, j: d[i] * d[j]), h)
      gaps.append([s - self.var * (c + (e == 0)) for e, (s, c) in enumerate(both)])
    return all(positive(g, a, b) for g in gaps)

  @staticmethod
  def square(term):
    return [sum(term(i, k - i) for i in range(3) if 0 <= k - i < 3) for k in range(5)]


def exact_check(rec, fits, tally):
  """Judge every center and checked box with the exact fits, objective first."""
  widths, score = [Q(rec["axes"][n].half_width) for n in rec["names"]], {}

  def judge(p):
    oks, nears = zip(*(f.judge(p) for f in fits))
    return all(oks), any(nears)

  for i, (p, status, estimate, _) in enumerate(rec["points"]):
    (ok, near), mean = judge(p), fits[0].mean(p)
    same = status == ("pass" if ok else "violation")
    assert same or (near and status != "unresolved"), p
    if near:
      tally[f"contact center: agrees {same}"] += 1
    if status == "pass":
      assert abs(estimate - mean) <= CONTACT * (1 + abs(mean))
      score[i] = rec["sign"] * mean
  for i, _, status, _, witness in rec["boxes"]:
    p, truth = rec["points"][i][0], "sampled"
    if len(p) == 1:
      truth = all(f.box(p[0] - widths[0], p[0] + widths[0]) for f in fits)
    if status == "violation":
      assert all(abs(u - v) <= r for u, v, r in zip(witness, p, widths))
      assert judge(witness) != (True, False), witness
    elif status == "pass" and len(p) > 1:
      for d in product((-1, Q(-1, 2), 0, Q(1, 2), 1), repeat=len(p)):
        assert judge(tuple(u + k * r for u, k, r in zip(p, d, widths)))[0], p
    assert status != "pass" or truth or judge(p)[1], p
    tally[f"box {status}: exactly robust {truth}"] += 1
  out = rec["published"]
  tally[f"grid {out['pointwise_status']}/{out['robust_status']}"] += 1
  if score:
    first, *ties = [i for i in score if score[i] == max(score.values())]
    kind = "tie" if ties else "winner"
    tally[f"exact {kind}: first reported {first == out['pointwise']}"] += 1


def quadratic(inputs):
  return _fit(inputs, model="full_quadratic", numeric=True).predictor


def noisy(levels, y, block=None):
  factor = dict(name="A", kind="numeric", levels=sorted(set(levels), key=Q))
  units = [dict(id=i, block=block, levels=[x], response=v) for i, (x, v) in enumerate(zip(levels, y))]
  return quadratic(dict(factors=[factor], units=units, test_level=0.05, power=0.8))


def fitted(module, rng, total):
  """Yield (name, record, exact fits or None)."""
  for k in range(total):
    a, b, c = rng.choice([("-1", "0", "1"), ("30", "32", "34"), ("0.1", "0.3", "0.5")])
    mirror = k % 3 == 0  # equal ends make settings on either side of the center tie exactly
    levels = [a, a, b, c, c] if mirror else rng.choice([[a, b, b, b, c], [a, a, b, c, c]])
    y = [rng.randint(-24, 24) / 8 for _ in levels]
    y = y[:3] + y[1::-1] if mirror else y
    z = {x: rng.randint(-24, 24) / 8 for x in (a, b, c)}
    z = [z[x] + rng.randint(0, 3) / 32 for x in levels]
    rows, span, limited = [(x,) for x in levels], Q(c) - Q(a), noisy(levels, z)
    low, high = limited.predict({"A": rng.randint(-10, 10) / 10})["one_sided"]
    low, high = round(16 * low) / 16, round(16 * high) / 16
    bounds = rng.choice([{"upper": high}, {"lower": low}, {"lower": low, "upper": high + 1}])
    step, n = span * rng.choice([1, 2, 5]) / 20, rng.randint(2, 21)
    low = Q(b) - step * (n - 1) / 2 if mirror else Q(a) - span * rng.randint(0, 1) / 10
    axes, goal = {"A": axis(low, step, n, span * rng.choice([0, 1, 2, 5]) / 40)}, rng.choice(GOALS)
    limits = [] if k % 6 == 0 else [_limit(limited, **bounds)]
    exact = [Exact(rows, y)] + [Exact(rows, z, **bounds)] * len(limits)
    yield f"noisy-{k}", run(module, None, noisy(levels, y), limits, axes, goal), exact
  limits = [_limit(noisy(levels, z, "other"), **bounds)]
  yield "block", run(module, None, noisy(levels, y), limits, axes, MAX), None
  # Zero residual SD: the interval collapses onto the mean, so a limit can touch it exactly.
  shapes, widths = [(5, 0, -1), (5, 1, -1), (0, 0, 0), (0, 0, 1)], ("0", ".5", "1.5", "1e-18")
  for (a, b, c), width, at, goal in product(shapes, widths, (-inf, 0, inf, None), GOALS):
    curve, touch = _curve(lambda x: a + b * x + c * x * x), a + b / 2 + c / 4
    x = [r for _, r in curve.settings]
    y = [float(a + b * u + c * u * u) for u in ((Q(r[0]) - 32) / 2 for r in x)]
    limit = 5.2 if at is None else nextafter(touch, at) if at else touch
    rec = run(module, None, curve, [_limit(curve, upper=limit)], {"A": axis(30, "0.5", 9, width)}, goal)
    yield f"collapsed-{a}{b}{c}-{width}-{at}", rec, [Exact(x, y), Exact(x, y, upper=limit)]
  inputs = _fixture("F")["inputs"]
  cube, units = quadratic(inputs), inputs["units"]
  exact = [Exact([u["levels"] for u in units], [u["response"] for u in units])]
  for w, goal in product(("0", "0.1", "0.3"), GOALS):
    axes = [("B", "-1.45", "0.9", 5), ("C", "1.35", "1.2", 5), ("A", "0.65", "1.3", 3)]
    axes = {name: axis(*rest, w) for name, *rest in axes}
    yield f"cube-{w}", run(module, None, cube, [], axes, goal), exact


# Shipped source and replacements

BOUND = "if bound is None:\n            bound = score\n        if"
MUTANTS = {
  "tables": [
    ("reverse=objective ==", "reverse=objective !="),
    ("candidates.sort(", "candidates.reverse(); candidates.sort("),  # later tie wins
    ("unresolved |= ", "unresolved &= "),
    ("if count < total:", "if False:"),  # partial scan called complete
    ('if robust_status == "infeasible":\n                robust', "if True:\n                robust"),
    (BOUND, BOUND.replace("bound is None", 'box["status"] == "pass"')),
    ("robust_status, bound = status, None", "robust_status = status"),
    ("if checked == cap:", "if checked > cap:"),
    ("remaining -= ", "remaining -= 0 * "),
  ],
  "fits": [
    ("high < b)", "high <= b)"),  # contact passes
    ("if all(surface.passes(", "if True or all(surface.passes("),  # box interior unchecked
    ("if any(not a <= x", "if False and any(not a <= x"),  # decimal range unchecked
  ],
}


def cases(module, part, sizes=(1, 2, 3, 4)):
  """Yield (name, record, exact fits), each already checked against the reference."""
  rng = random.Random(1224)
  if part == "tables":
    for k, rec in enumerate(tables(module, _curve(lambda x: 0.0), quadratic(_fixture("F")["inputs"]), rng, sizes)):
      yield f"table-{k}", rec, None
    return
  for name, rec, exact in fitted(module, rng, 600):
    assert agrees(rec), (name, rec["published"])
    yield name, rec, exact


def main():
  parts, emit = [a for a in sys.argv[1:] if a != "--emit"], "--emit" in sys.argv
  tally = Counter()
  for part in parts or ["tables", "fits", "mutants"]:
    for k, (name, rec, exact) in enumerate(cases(shipped, part) if part in MUTANTS else ()):
      tally[f"{part} checked"] += 1
      if exact:
        exact_check(rec, exact, tally)
      if emit and (part == "fits" or k % 500 == 0):
        show = lambda v: getattr(v, "model_dump", v.__str__)()
        print(json.dumps({"case": name, **rec}, default=show))
    for kind, edits in MUTANTS.items() if part == "mutants" else ():
      for old, new in edits:
        source, module = open(shipped.__file__).read(), types.ModuleType("mutant")
        assert source.count(old) == 1, old
        exec(source.replace(old, new), module.__dict__)
        try:
          for _, rec, exact in cases(module, kind, (1, 2)):
            if exact:
              exact_check(rec, exact, Counter())
          sys.exit(f"mutant survived: {new}")
        except AssertionError:
          tally["mutants rejected"] += 1
  print(*(f"{n:7} {key}" for key, n in sorted(tally.items())), sep="\n", file=sys.stderr)


if __name__ == "__main__":
  main()
