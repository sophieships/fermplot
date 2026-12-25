"""Replay the Lean support decision against exact leverages on production QR factors.

python replay_support.py [checker command ...]   compare every answer; default .build/support
python replay_support.py --model                 the same checks without running a checker

The question is whether h(q) <= (1 + slack) max h(x) over the fitted rows x, where
h(q) = q (XᵀX)⁻¹ qᵀ. The checker sees X, a factor U, a claimed error k, the slack and q.

Contract, proved in SupportMain.lean for every input text:
  within      means h(q) <= (1 + slack) max h(x)                   (checkSupport_sound)
  beyond      means h(q) >  (1 + slack) max h(x)                   (checkSupport_sound)
  unresolved  says nothing about h(q)
  A fitted row is within at every slack >= 0 if ‖UᵀXᵀXU − I‖∞ <= k <= 10⁻⁸  (checkSupport_tested).

Finite sample, checked here. The compiled program gives the expected word on the listed inputs.
  truth()  support_oracle.Oracle eliminates on XᵀX in rational arithmetic and never sees U or k.
           Every expected within or beyond must equal it.
  model()  a Python copy of the Lean rule. It is the only source of an expected unresolved.
The counts of resolved near-boundary rows describe these designs and this machine's QR.
A query is the exact row given: rounding a natural setting to its codes happens before it.
"""

import math
import os
import random
import subprocess
import sys
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent

from check_covariance import PM, QUAD, cases, collinear, designs, form, shipped, tr  # noqa: E402
from replay_covariance import CAP, agree, below, require, tokens  # noqa: E402
from support_oracle import Oracle  # noqa: E402
from support_repro import (  # noqa: E402
    CASES, HIDDEN, Refusal, by_natural, fit, pairs, prediction_covariance_error_bound,
    standard,
)

SLACK = F(1, 10**9)  # production's relative leverage tolerance
TINY = F(1, 2**90)
OFFSETS = [sign * F(1, 10**e) for e in (12, 10, 9, 8, 6) for sign in (-1, 1)]
DECIDED = ("within", "beyond")


def text(ref, k, slack, q) -> str:
    return " ".join(["support-check-v1", *tokens(ref.x, ref.u, k).split()[1:], str(slack), *map(str, q)])


def model(ref, k, slack, q) -> str:
    """The rule of judgeSupport for a parsed request."""
    if not ref.epsilon <= k <= CAP:
        return "unresolved"
    m, value, beyond = 1 + slack, form(q, ref.cov, q), True
    for x in ref.x:
        y, cross = form(x, ref.cov, x), form(q, ref.cov, x)
        t = value - m * y
        spread, room = 4 * m * k * k * (value * y - cross * cross), (1 - k * k) * t * t
        if t <= 0 and spread <= room:
            return "within"
        beyond = beyond and t > 0 and spread < room
    return "beyond" if beyond else "unresolved"


def separate(ref, k, slack, q) -> bool:
    """Would a bound of 1 ± k on each leverage, without the cross product, decide?"""
    value = form(q, ref.cov, q)
    top = (1 + slack) * max(form(x, ref.cov, x) for x in ref.x)
    return value * (1 + k) <= top * (1 - k) or value * (1 - k) > top * (1 + k)


class Design:
    def __init__(self, name, x, u, value):
        self.name, self.ref = name, agree(name, x, u, value, rank_policy=True)
        self.oracle, rows = Oracle(np.asarray(x)), self.ref.x
        require(self.oracle.h == [form(r, self.ref.inv, r) for r in rows], f"{name}: two exact leverages")
        require(all(r[0] == 1 for r in rows), f"{name}: no intercept")
        self.k = self.ref.epsilon
        self.top = rows[self.oracle.h.index(self.oracle.top)]
        self.middle = [sum(c) / len(rows) for c in tr(rows)]

    def truth(self, slack, q) -> str:
        return "within" if self.oracle.leverage(q) <= (1 + slack) * self.oracle.top else "beyond"

    def near(self, rng, offset):
        """A row with h(q) / ((1 + SLACK) max h(x)) − 1 ≈ offset, in a random direction.

        With an intercept, h(middle + step) = h(middle) + h(step) for a combination of
        centered rows, so one square root sets the size.
        """
        step = []
        while not any(step):
            weights = [rng.randint(-9, 9) for _ in self.ref.x]
            step = [sum(w * (v - c) for w, v in zip(weights, column, strict=True))
                    for column, c in zip(tr(self.ref.x), self.middle, strict=True)]
        room = self.oracle.top * (1 + SLACK) * (1 + offset) - self.oracle.leverage(self.middle)
        size = F(math.sqrt(room / self.oracle.leverage(step)))
        return [c + size * s for c, s in zip(self.middle, step, strict=True)]


class Replay:
    def __init__(self):
        self.good, self.bad = [], []
        self.groups, self.gained = Counter(), Counter()

    def add(self, group, design, q, k, slack, want=None) -> None:
        ref, name = design.ref, f"{group}: {design.name}, k {float(k):.2e}, slack {float(slack):.2e}"
        word, truth = model(ref, k, slack, q), design.truth(slack, q)
        require(word in (truth, "unresolved"), f"{name}: rule says {word}, exact leverages say {truth}")
        require(want in (None, word), f"{name}: expected {want}, rule says {word}")
        self.good.append((name, text(ref, k, slack, q), word))
        self.groups[group, word] += 1
        if word in DECIDED and not separate(ref, k, slack, q):
            self.gained[group] += 1

    def run(self, command) -> None:
        mixed = [self.good[0], self.bad[0], self.good[-1]]
        env, wrong = {"LEAN_PATH": ".build", **os.environ}, []
        batches = {"well formed": self.good, "malformed": self.bad, "mixed": mixed}
        for batch, inputs in batches.items():
            with TemporaryDirectory() as folder:
                paths = [Path(folder, str(i)) for i in range(len(inputs))]
                for path, (_, content, _) in zip(paths, inputs, strict=True):
                    path.write_text(content)
                done = subprocess.run([*command, *paths], cwd=HERE, env=env, capture_output=True, text=True)
            lines = done.stdout.splitlines()
            require(len(lines) == len(inputs), f"{batch}: {len(lines)} answers for {len(inputs)} inputs,"
                    f" exit status {done.returncode}\n{done.stderr[-2000:]}")
            wrong += [f"{name}: expected {want}, checker printed {got}"
                      for (name, _, want), got in zip(inputs, lines, strict=True) if got != want]
            status = 0 if batch == "well formed" else 2
            if done.returncode != status:
                wrong.append(f"{batch}: exit status {done.returncode}, expected {status}")
        require(not wrong, f"{len(wrong)} answers\n" + "\n".join(wrong[:20]))


def studies():
    """Fits made by the production study path, with the settings that made them."""
    for name, (points, kind, number, _) in CASES.items():
        yield name, points, fit(points, kind, number)
    for name, (points, kind) in standard().items():
        yield name, points, fit(points, kind, True)
    for size in (3, 5, 6, 7):
        for i, points in enumerate(pairs(size, 6, 3, random.Random(f"support/{size}"))):
            yield f"pair 10^{size} #{i}", points, fit(points)


def matrices():
    """Fixtures, then factors that the production QR computes for given matrices."""
    for name, x, u, *_ in cases():
        yield Design(f"fixture {name}", x, u, shipped(x, u)[1])
    extra = [QUAD, *(collinear(k) for k in (0, 8, 16, 20))]
    for i, x in enumerate([*extra, *designs(np.random.default_rng(1224))]):
        fitted, value = shipped(x)
        yield Design(f"matrix {i}", x, fitted.r_inv, value)


def check_design(replay, d, rng) -> None:
    if d.k > CAP:  # The checker must refuse to use this factor.
        for q in (d.top, d.middle):
            replay.add("factor error over the cap", d, q, CAP, SLACK, "unresolved")
        return
    for row in dict.fromkeys(map(tuple, d.ref.x)):
        replay.add("fitted row, zero slack", d, list(row), d.k, F(0), "within")
    replay.add("fitted row, k at the cap", d, d.top, CAP, F(0), "within")
    replay.add("fitted row, production slack", d, d.top, CAP, SLACK, "within")
    replay.add("clear interior", d, d.middle, CAP, F(0), "within")
    replay.add("clear interior", d, [F(0)] * len(d.top), CAP, F(0), "within")
    if d.k:
        replay.add("understated k", d, d.middle, below(d.k), SLACK, "unresolved")
    # A multiple of the top row meets the boundary exactly at slack scale² − 1.
    scale = 1 + F(1, 2**30)
    longer = [scale * v for v in d.top]
    replay.add("multiple of the top row, on the boundary", d, longer, d.k, scale**2 - 1, "within")
    replay.add("multiple of the top row, 2⁻⁹⁰ past it", d, longer, d.k, scale**2 - 1 - TINY)
    if len(d.top) == 1:  # Intercept only: every row is a multiple of every other.
        return
    for offset in (F(1, 1000), F(1), F(1000)):
        replay.add("clear extrapolation", d, d.near(rng, offset), CAP, SLACK, "beyond")
    for offset in OFFSETS:
        q = d.near(rng, offset)
        side = "outside" if offset > 0 else "inside"
        replay.add(f"near boundary, {side}, rational row", d, q, d.k, SLACK)
        replay.add("near boundary, binary64 row", d, [F(float(v)) for v in q], d.k, SLACK)
        if abs(offset) <= F(1, 10**10):
            replay.add("near boundary, k at the cap", d, q, CAP, SLACK)
    q = d.near(rng, F(1, 10**6))
    edge = d.oracle.leverage(q) / d.oracle.top - 1
    replay.add("other row, on the boundary", d, q, d.k, edge)


def check_studies(replay, rng) -> None:
    for name, points, result in studies():
        if isinstance(result, Refusal):
            print(f"{name}: production refuses the fit")
            continue
        p = result.predictor
        d = Design(name, p.fit.x, p.fit.r_inv, prediction_covariance_error_bound(p.fit))
        lost = [i for i, v in enumerate(points) if by_natural(p, v).status == HIDDEN]
        verdict = "accepted" if d.k <= CAP else "over the cap, so unresolved"
        if name in CASES or lost:
            print(f"{name}: factor error {float(d.k):.1e} {verdict}; production labels fitted runs"
                  f" {lost} {HIDDEN}")
        if name == "6 runs, as reported":
            require(d.k <= CAP, f"{name}: the factor must pass for this counterexample to count")
            for r in d.ref.x:
                for k in (d.k, CAP):
                    for slack in (F(0), SLACK):
                        replay.add("six-run counterexample", d, r, k, slack, "within")
        if name == "Box-Behnken":
            design = p.design
            corner = design.row(dict(enumerate((1.0,) * 3, start=design.offset)))
            require(p.predict(dict.fromkeys("ABC", 1.0))["support"]["status"] == HIDDEN, "corner label")
            replay.add("Box-Behnken corner", d, [F(v) for v in corner.tolist()], CAP, SLACK, "beyond")
        check_design(replay, d, rng)


def check_exact_factor(replay) -> None:
    """With U = I/4 and XᵀX = 16 I the factor is exact, so k alone decides what is resolved."""
    u = np.eye(4) / 4
    d = Design("exact factor", PM, u, shipped(PM, u)[1])
    require(d.k == 0 and d.oracle.top == F(1, 4), "exact factor")  # Every row is (±1)⁴, so h = 4/16.
    # Worked by hand: q = (1, 2, 0, 0) has h = 5/16, a quarter above the maximum.
    for q, edge in (([1, 2, 0, 0], F(1, 4)), ([1, 1, 1, 2], F(3, 4)), ([1, 0, 0, 3], F(3, 2))):
        q = [F(v) for v in q]
        for slack, word in ((edge, "within"), (edge - TINY, "beyond"), (edge + TINY, "within")):
            replay.add("exact factor, k = 0", d, q, F(0), slack, word)
            replay.add("exact factor, k at the cap", d, q, CAP, slack, "unresolved")
        replay.add("exact factor, k at the cap, clear", d, q, CAP, edge - F(1, 10**6), "beyond")
        replay.add("exact factor, k at the cap, clear", d, q, CAP, edge + F(1, 10**6), "within")
    for q in d.ref.x[:4]:
        for k in (CAP + TINY, F(1, 2), F(1)):
            replay.add("claimed k over the cap", d, q, k, SLACK, "unresolved")


def malformed(replay) -> None:
    ref = agree("malformed base", PM, np.eye(4) / 4, F(0))
    good = text(ref, CAP, SLACK, ref.x[0]).split()
    head, n, p, *rest = good
    entries, k, slack, query = rest[:-6], rest[-6], rest[-5], rest[-4:]
    for name, words in {
        "covariance header": ["covariance-check-v1", *good[1:]],
        "covariance request": tokens(ref.x, ref.u, CAP).split(),
        "later version": ["support-check-v2", *good[1:]],
        "missing slack": [head, n, p, *entries, k, *query],
        "short query": good[:-1],
        "long query": [*good, "1"],
        "expected word after the query": [*good, "within"],
        "missing entry": [head, n, p, *rest[1:]],
        "fewer rows": [head, int(n) - 1, p, *rest],
        "swapped sizes": [head, p, n, *rest],
        "no rows": [head, 0, p, *entries[int(n) * int(p):], k, slack, *query],
        "no columns": [head, n, 0, k, slack],
        "negative size": [head, f"-{n}", p, *rest],
        "zero denominator": [*good[:-1], "1/0"],
        "decimal slack": [head, n, p, *entries, k, "1e-9", *query],
        "negative slack": [head, n, p, *entries, k, -TINY, *query],
        "not a number": [head, n, p, *entries, "nan", slack, *query],
        "only the header": [head],
        "empty": [],
    }.items():
        replay.bad.append((f"malformed: {name}", " ".join(map(str, words)), "malformed"))


def main(command) -> None:
    replay, rng = Replay(), random.Random(1224)
    check_exact_factor(replay)
    check_studies(replay, rng)
    for d in matrices():
        check_design(replay, d, rng)
    malformed(replay)
    for needed in (
        ("near boundary, inside, rational row", "within"),
        ("near boundary, outside, rational row", "beyond"),
        ("near boundary, k at the cap", "unresolved"),
        ("other row, on the boundary", "unresolved"),
        ("multiple of the top row, 2⁻⁹⁰ past it", "beyond"),
    ):
        require(replay.groups[needed], f"no case for {needed}")
    if command != ["--model"]:
        replay.run(command or [".build/support"])
    print(f"\n{'group':42} {'within':>7} {'beyond':>7} {'unresolved':>10}  needs the cross product")
    for group in dict.fromkeys(g for g, _ in replay.groups):
        within, beyond, open_ = (replay.groups[group, w] for w in (*DECIDED, "unresolved"))
        print(f"{group:42} {within:7} {beyond:7} {open_:10}  {replay.gained[group]}")
    print(f"\nEvery expected within or beyond among {len(replay.good)} inputs equals the exact comparison.")
    if command == ["--model"]:
        print("No checker was run.")
        return
    print(f"Checker answers and exit statuses match on {len(replay.good)} well-formed and"
          f" {len(replay.bad)} malformed inputs.")
    print("This covers the listed inputs. checkSupport_sound states the result for all inputs.")


if __name__ == "__main__":
    main(sys.argv[1:])
