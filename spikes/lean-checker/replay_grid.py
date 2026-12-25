"""Replay production grid searches in Lean, from the outcomes that production recorded.

python replay_grid.py [part ...]    run the named parts, or all of them in turn
python replay_grid.py --print part  write the Lean source instead of checking it

fits      the shipped `search_equipment_grid` on fresh fits, with its own center and box outcomes
cap       one such search that the shipped limit of 4096 settings stops early
stubs     the same shipped search over stub outcomes, for open centers, open boxes and partial scans
controls  altered copies of those searches, each with the exact refusal or list of differences
mutants   edited copies of the shipped search on real fits, which must differ

`grid_oracle.run` records every center and box outcome that a call used. The published fields come
from the returned value. Every binary64 score is passed as its exact rational. Lean rebuilds the
grid from the axis strings, ranks the outcomes and compares the published fields. The kernel
evaluates each comparison.

Proved for every search with no differences, in GridReplay.lean (replay_sound): if the recorded
outcomes and reported scores are right, then so are the published totals, winners, `optimal` and
`infeasible` statuses and score bound.

Observed here, on the listed calls only: production's fields equal the recomputed ones. The count
of passing centers is compared too, but replay_sound says nothing about it.

Outside both: whether an outcome or a score is right for the fit (grid_oracle.py samples that), the
box checking order, budgets and split counts, why an open box is `unresolved` or `budget_exhausted`,
and `rejected_example`. The transcription in this file is trusted.
"""

import os
import random
import re
import subprocess
import sys
import types
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction as Q
from math import inf, nextafter
from pathlib import Path

import grid_oracle as oracle

HERE = Path(__file__).resolve().parent

SEED = 20261224  # not the oracle's seed, so these are new noisy fits and tables
CAP_AXES = [("A", "0.65", "0.1625"), ("B", "-1.45", "0.225"), ("C", "1.35", "0.3")]
MUTATED = 0, 1, 4, 5  # ranking reversed, later tie wins, open box ignored, wrong bound
AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
CENTER = {"pass": ".pass", "violation": ".fail", "unresolved": ".unresolved"}
BOX = CENTER | {"budget_exhausted": ".unresolved"}
STATUS = {"budget_exhausted": ".budgetExhausted"}
AGREES, DIFFERS = "= .ok []", "≠ .ok []"


@dataclass(frozen=True)
class Search:
    """One production call. Settings are tuples in design order and every number is exact."""

    goal: str
    axes: tuple  # (low, high, step)
    cells: tuple  # (setting, center status, score, box status or None)
    total: int
    evaluated: int
    feasible: int
    pointwise_status: str
    pointwise: tuple | None  # (setting, score)
    robust_status: str
    robust: tuple | None
    bound: Q | None


# Production


def recorded(cases, module=oracle.shipped):
    """Yield (name, Search) for each oracle case, reading the published fields from the raw result."""
    search, results = module.search_equipment_grid, []

    def keep(*args, **options):
        results.append((options["objective"].value, search(*args, **options)))
        return results[-1][1]

    module.search_equipment_grid = keep
    try:
        for name, rec in cases:
            [(goal, out)] = results
            results.clear()
            yield name, transcribe(rec, goal, out)
    finally:
        module.search_equipment_grid = search


def named(point):
    return point and (oracle.natural(point), Q(point["estimate"]))


def transcribe(rec, goal, out):
    boxes = {i: status for i, _, status, _, _ in rec["boxes"]}
    points = enumerate(rec["points"])
    first, bound = out["pointwise"], out["robust_bound"]
    return Search(
        goal=goal,
        axes=tuple(tuple(map(Q, (a.low, a.high, a.step))) for a in map(rec["axes"].get, rec["names"])),
        cells=tuple((p, status, score, boxes.get(i)) for i, (p, status, score, _) in points),
        total=out["total_points"],
        evaluated=out["evaluated_points"],
        feasible=out["feasible_points"],
        pointwise_status=out["pointwise_status"],
        pointwise=named(first and first["center"]),
        robust_status=out["robust_status"],
        robust=named(out["robust"]),
        bound=None if bound is None else Q(bound),
    )


def fits():
    """Searches of real fits: every center and box outcome is production's own."""
    cases = oracle.fitted(oracle.shipped, random.Random(SEED), 120)
    yield from recorded((name, rec) for name, rec, _ in cases)


def cap():
    """One real fit on 17 x 17 x 17 settings, where the shipped limit stops the scan at 4096."""
    fit = oracle.quadratic(oracle._fixture("F")["inputs"])
    axes = {n: oracle.axis(low, step, 17, "0.01") for n, low, step in CAP_AXES}
    yield from recorded(  # one call for each goal, made while recorded() is listening
        (goal.value, oracle.run(oracle.shipped, None, fit, [], axes, goal)) for goal in oracle.GOALS[:1]
    )


def stubs():
    """The shipped search over stub outcomes, for open centers, open boxes and partial scans."""
    flat = oracle._curve(lambda x: 0.0)
    cube, rng = oracle.quadratic(oracle._fixture("F")["inputs"]), random.Random(SEED)

    def calls():
        for k in range(300):
            names = "A" if k % 3 else "ABC"
            size = {n: rng.randint(1, 4 if names == "ABC" else 9) for n in names}
            low = {n: Q(rng.randint(-9, 9), 10) for n in names}
            axes = {n: oracle.axis(low[n], Q(rng.randint(1, 9), 40), size[n]) for n in names}
            bad = oracle.REJECT[: rng.randint(1, 2)]
            cells = [
                (rng.choice([0.0, -0.0, 0.1, nextafter(0.1, 1)]), *rng.choice(oracle.BOXES))
                if rng.random() < 0.7 else rng.choice(bad)
                for _ in range(oracle.prod(size.values()))
            ]
            caps, goal = (rng.choice([5, 4096]), rng.choice([2, 32]), 6), rng.choice(oracle.GOALS)
            fit = cube if names == "ABC" else flat
            yield f"stub-{k}", oracle.table(oracle.shipped, fit, axes, cells, caps, goal)

    yield from recorded(calls())


# Lean source


def lean(value):
    match value:
        case None:
            return "none"
        case Q():
            return f"(mkRat ({value.numerator}) {value.denominator})"
        case (tuple() as point, Q() as score):
            return f"(some ({lean(point)}, {lean(score)}))"
        case tuple():
            return f"[{', '.join(map(lean, value))}]"
    raise TypeError(value)


def optional(value):
    return "none" if value is None else f"(some {value})"


def literal(s):
    axes = ", ".join(f"⟨{', '.join(map(lean, a))}⟩" for a in s.axes)
    cells = ",\n    ".join(
        f"⟨{lean(p)}, {CENTER[c]}, {optional(v if v is None else lean(v))}, {optional(b and BOX[b])}⟩"
        for p, c, v, b in s.cells
    )
    status = [STATUS.get(v, f".{v}") for v in (s.pointwise_status, s.robust_status)]
    return (
        f"⟨.{s.goal}, [{axes}], [{cells}],\n    {s.total}, {s.evaluated}, {s.feasible}, "
        f"{status[0]}, {lean(s.pointwise)}, {status[1]}, {lean(s.robust)}, "
        f"{optional(s.bound if s.bound is None else lean(s.bound))}⟩"
    )


def source(expected):
    """One statement for each (name, search, expected replay), evaluated by the kernel."""
    lines = ["import GridReplay", "set_option maxRecDepth 100000", "open Spike.Grid"]
    for i, (name, s, want) in enumerate(expected):
        lines.append(f"/- {name} -/ def s{i} : Search :=\n  {literal(s)}")
        lines.append(f"theorem replayed{i} : s{i}.replay {want} := by decide +kernel")
        lines.append(f"#print axioms replayed{i}")
    return "\n".join(lines) + "\n"


def rejected(expected):
    """Lean's complaints, empty when it proved every statement from its three standard axioms."""
    env = {"LEAN_PATH": ".build", **os.environ}
    command = ["lean", "-j1", "-DwarningAsError=true", "--stdin"]
    done = subprocess.run(command, cwd=HERE, env=env, input=source(expected), capture_output=True, text=True)
    log = " ".join((done.stdout + done.stderr).split())
    reports = re.findall(r"'replayed\d+' (?:does not depend on any axioms|depends on axioms: \[(.*?)\])", log)
    used = {name for report in reports for name in report.split(", ") if name}
    if done.returncode == 0 and len(reports) == len(expected) and used <= AXIOMS:
        return ""
    return log or "no output"


# Controls


def nudge(score):
    return Q(nextafter(float(score), inf))


def controls():
    """Altered copies of agreeing searches, each with the exact answer Lean must give."""
    pool = [s for _, s in [*fits(), *stubs()]]

    def find(test):
        return next(s for s in pool if test(s))

    def differs(*fields):
        return f"= .ok [{', '.join(f'.{f}' for f in fields)}]"

    def passing(s):
        return [(p, v) for p, c, v, _ in s.cells if c == "pass"]

    full = find(lambda s: len(s.axes) == 1 and len(s.cells) > 3 and s.robust_status == "optimal")
    c = full.cells
    moved = (tuple(x + Q(1, 10**30) for x in c[2][0]), *c[2][1:])
    for name, cells, row in [
        ("first setting omitted", c[1:], 0),
        ("setting omitted", c[:2] + c[3:], 2),
        ("setting repeated", c[:2] + c[1:], 2),
        ("settings swapped", (c[0], c[2], c[1], *c[3:]), 1),
        ("setting moved by 1e-30", (*c[:2], moved, *c[3:]), 2),
        ("setting beyond the grid", (*c, moved), len(c)),
    ]:
        yield name, replace(full, cells=cells), f"= .error (.coverage {row})"
    low, high, step = full.axes[0]
    yield "axis step negated", replace(full, axes=((high, low, -step),)), "= .error .axes"
    failing = find(lambda s: any(x[1] == "violation" for x in s.cells))
    k = next(i for i, x in enumerate(failing.cells) if x[1] == "violation")
    cells = (*failing.cells[:k], (*failing.cells[k][:3], "pass"), *failing.cells[k + 1 :])
    setting = lean(failing.cells[k][0])
    yield "box passes at a failing center", replace(failing, cells=cells), f"= .error (.outcome {setting})"

    # The last setting dropped: the scan is partial, so nothing is known to be best.
    want = differs("evaluated", *(["feasible"] if c[-1][1] == "pass" else []), "pointwiseStatus")
    if full.pointwise[0] != c[-1][0] != full.robust[0]:
        want = want[:-1] + ", .robustStatus, .robustBound]"
        yield "last setting omitted", replace(full, cells=c[:-1]), want
    for field, key in [("total", "total"), ("evaluated", "evaluated"), ("feasible", "feasible")]:
        yield f"{field} off by one", replace(full, **{key: getattr(full, key) + 1}), differs(field)

    tied = find(lambda s: s.pointwise and [v for _, v in passing(s)].count(s.pointwise[1]) > 1)
    later = [r for r in passing(tied) if r[1] == tied.pointwise[1]][1]
    yield "later tied center named", replace(tied, pointwise=later), differs("pointwise")
    p, v = full.pointwise
    yield "center score one ulp high", replace(full, pointwise=(p, nudge(v))), differs("pointwise")
    yield "bound one ulp high", replace(full, bound=nudge(full.bound)), differs("robustBound")
    yield "robust setting withheld", replace(full, robust=None), differs("robust")

    cut = find(lambda s: s.evaluated < s.total and s.robust)
    both = dict(pointwise_status="optimal", robust_status="optimal")
    yield "partial scan called optimal", replace(cut, **both), differs("pointwiseStatus", "robustStatus")
    both = dict.fromkeys(both, "unresolved")
    yield "partial scan called unresolved", replace(cut, **both), differs("pointwiseStatus")
    rival = find(lambda s: s.pointwise_status == "optimal" and s.robust and s.robust_status != "optimal")
    yield "provisional box called optimal", replace(rival, robust_status="optimal"), differs("robustStatus")
    if rival.robust[1] != rival.bound:
        yield "bound taken from the passing box", replace(rival, bound=rival.robust[1]), differs("robustBound")
    unknown = find(lambda s: s.pointwise_status == "unresolved" and s.pointwise is None)
    both = dict.fromkeys(both, "infeasible")
    yield "unknown called infeasible", replace(unknown, **both), differs("pointwiseStatus", "robustStatus")


def mutants():
    """Edited copies of the shipped search on real fits. Lean must prove that each one disagrees."""
    for old, new in [oracle.MUTANTS["tables"][i] for i in MUTATED]:
        text, module = Path(oracle.shipped.__file__).read_text(), types.ModuleType("mutant")
        assert text.count(old) == 1, old
        exec(text.replace(old, new), module.__dict__)
        records = []  # the oracle picks the call, Lean judges it
        cases = oracle.fitted(module, random.Random(SEED), 6)
        calls = ((name, records.append(rec) or rec) for name, rec, _ in cases)
        name, s = next(c for c in recorded(calls, module) if not oracle.agrees(records[-1]))
        yield f"{name} with {' '.join(new.split())}", s, DIFFERS


def main(args):
    parts = {"fits": fits, "cap": cap, "stubs": stubs, "controls": controls, "mutants": mutants}
    show, names = "--print" in args, [a for a in args if a != "--print"] or list(parts)
    for part in names:
        cases = list(parts[part]())
        expected = [c if len(c) == 3 else (*c, AGREES) for c in cases]
        if show:
            print(source(expected))
            continue
        if log := rejected(expected):
            sys.exit(f"{part}: Lean rejected the replay\n{log[:4000]}")
        if part == "controls":  # the harness must notice when these are claimed to agree
            log = rejected([(name, s, AGREES) for name, s, _ in expected])
            if log.count(" error: ") != len(expected):
                sys.exit(f"Lean did not reject every altered search\n{log[:4000]}")
        tally = Counter(f"{s.pointwise_status}/{s.robust_status}" for _, s, _ in expected)
        print(f"{part}: {len(expected)} searches, {sum(len(s.cells) for _, s, _ in expected)} settings")
        if part in ("controls", "mutants"):
            print(*(f"  {want:52} {name}" for name, _, want in expected), sep="\n")
        else:
            ties = sum([v for _, c, v, _ in s.cells if c == "pass"].count(s.pointwise[1]) > 1
                       for _, s, _ in expected if s.pointwise)
            print(*(f"  {n:5} {kind}" for kind, n in sorted(tally.items())), sep="\n")
            print(f"  {ties:5} tied at the best center score")


if __name__ == "__main__":
    main(sys.argv[1:])
