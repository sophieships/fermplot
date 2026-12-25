"""Check the planner's shipped I and target efficiency bounds with the Lean checker.

python replay_efficiency.py [checker command ...]

The default command is .build/efficiency. The designs are the calls that compare_designs makes in
check_efficiency.captured() and the caller-shaped part of check_efficiency.cases(). Expected answers
come from check_efficiency.oracle, never from Lean. Lean does not check the D bound here: it is only
compared with the oracle. Exit status 1 means that some answer differed.
"""

import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
from functools import cache
from math import inf, lcm, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.design_planner import certificates
from check_efficiency import agrees, caller_shaped, captured, cases, eye, gram, oracle, run, solve, times

HERE = Path(__file__).resolve().parent
KINDS = {"prediction": 1, "target": 2}  # position in the oracle's (D, I, c)
CODES = {"accept": 0, "reject": 2}
exact = cache(oracle)


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAILED {message}")


def words(rows) -> str:
    return " ".join(str(F(v)) for row in rows for v in row)


def problem(case, kind, bound, revision="v1") -> str:
    """The claim that `bound` holds for `case`, with every binary64 number written exactly."""
    free = range(case.existing, len(case.design) - case.centers)
    rows = [f"{'free' if i in free else 'fixed'} {words([x])}" for i, x in enumerate(case.design)]
    goal = f"{len(case.predictions)} {words(case.predictions)}" if kind == "prediction" else case.target
    sizes = len(case.design), len(case.design[0]), len(case.pool)
    return " ".join(map(str, (f"{kind}-efficiency-v1", revision, *sizes, *rows, words(case.pool), goal, F(bound))))


@cache
def scaled_inverse(design):
    p = len(design[0])
    inverse = solve(gram(design, p), eye(p))[1]
    d = lcm(*(v.denominator for r in inverse for v in r))
    return d, [[v * d for v in r] for r in inverse]


def proof(case, kind):
    """The integer multiple `c` of the exact inverse, its scale `d` and each pool row's sensitivity."""
    d, c = scaled_inverse(case.design)
    if kind == "prediction":
        g = times(times(c, gram(case.predictions, len(c))), c)
    else:
        column = [r[case.target] for r in c]
        g = [[a * b for b in column] for a in column]
    pool = [[F(v) for v in x] for x in case.pool]
    return d, c, [sum(a * v * b for a, r in zip(x, g, strict=True) for v, b in zip(r, x, strict=True)) for x in pool]


def certificate(raw, d, c, peak) -> str:
    return f"{raw} {d} {words(c)} {peak}"


def proved(case, kind, bound):
    """Return a certificate and whether the bound follows from the sensitivity ratio."""
    raw, (d, c, gains) = problem(case, kind, bound), proof(case, kind)
    covered = set(case.parts()[1]) <= set(case.pool)
    return raw, certificate(raw, d, c, max(gains)), covered and F(bound) <= exact(case).exact[KINDS[kind]]


def attempts(case, bounds):
    """Yield (group, problem, certificate, wanted) for the shipped (D, I, c) `bounds` of one design."""
    held = replace(case, existing=case.existing + 1)
    freed = replace(case, existing=0, centers=0)
    first = case.design[case.existing]
    bare = replace(case, pool=tuple(x for x in case.pool if x != first))
    for kind, at in KINDS.items():
        bound, (d, c, gains) = bounds[at], proof(case, kind)
        peak, above = max(gains), nextafter(bounds[at], inf)
        raw, good, true = proved(case, kind, bound)
        yield "shipped bound", raw, good, true
        yield "one ulp up", *proved(case, kind, above)

        bumped = [[v + (i == 0 and j == len(c) - 1) for j, v in enumerate(r)] for i, r in enumerate(c)]
        negative = [[-v for v in r] for r in c]
        for wrong in ((d, bumped), (d + 1, c), (-d, negative)):
            yield "wrong inverse", raw, certificate(raw, *wrong, peak), False
        yield "peak too low", raw, certificate(raw, d, c, peak - F(1, 10**30)), False

        # The changed problem with a correct certificate, then with the certificate of the old problem.
        top = case.pool[gains.index(peak)]
        wide = replace(case, pool=(*case.pool, tuple(2 * v for v in top)))
        changes = {"free run held": held, "held runs freed": freed, "wider pool": wide, "free run not in pool": bare}
        for group, changed in changes.items():
            if changed != case:
                new = proved(changed, kind, bound)
                yield group, *new
                yield "stale certificate", new[0], good, False
        yield "stale certificate", problem(case, kind, bound, "v2"), good, False
        yield "stale certificate", problem(case, kind, above), good, False
        wider = problem(wide, kind, bound)
        yield "old peak, wider pool", wider, certificate(wider, d, c, peak), False

        # Holding a free run can raise the bound. The raised claim must fail while that run is free.
        raised = exact(held).lower[at]
        yield "raised, run held", *proved(held, kind, raised)
        yield "raised, run free", *proved(case, kind, raised)


# Each of these must occur. A group outside MIXED may have no other answer.
NEEDED = {
    ("shipped bound", "accept"), ("one ulp up", "reject"), ("wrong inverse", "reject"), ("peak too low", "reject"),
    ("stale certificate", "reject"), ("old peak, wider pool", "reject"), ("wider pool", "reject"),
    ("free run not in pool", "reject"), ("free run held", "accept"), ("held runs freed", "reject"),
    ("raised, run held", "accept"), ("raised, run free", "reject"),
}
MIXED = {"held runs freed", "raised, run free"}


def emitted():
    """Yield (case, bounds) for each efficiency call in compare_designs, as its JSON response has them."""
    os.environ.setdefault("DATABASE_URL", "postgresql+psycopg:///unused")
    from app.services.design_planner import preview

    made, sent = [], []
    efficiency, compare = certificates.efficiency, preview.compare_designs

    def record(*args):
        made.append(efficiency(*args))
        return made[-1]

    def respond(*args):
        response = compare(*args)
        sent.extend(p["efficiency"] for p in json.loads(response.model_dump_json())["proposals"])
        return response

    certificates.efficiency, preview.compare_designs = record, respond
    try:
        calls = captured()
    finally:
        certificates.efficiency = preview.efficiency = efficiency
        preview.compare_designs = compare
    require(len(calls) == len(made) and all(made), f"{len(calls)} calls, {len(made)} results, or one withheld")
    made = [json.loads(r.model_dump_json()) for r in made]
    require(all(e in sent for e in made) and all(e in made for e in sent if e), "responses and results differ")
    for case, e in zip(calls, made, strict=True):
        bounds = tuple(e[f"{k}_efficiency_lower_bound"] for k in "dic")
        counts = e["pool"], e["pool_size"], e["fixed_count"], e["added_count"]
        require(caller_shaped(case) and agrees((bounds, counts), exact(case)), f"{case.name}: shipped {bounds}")
        yield case, bounds


def selected():
    """Yield (case, bounds) for every caller-shaped case that the shipped function does not withhold."""
    for case, expected in cases():
        if caller_shaped(case):
            got = run(certificates.efficiency, case)
            require(agrees(got, expected), f"{case.name}: shipped {got}, exact {expected}")
            if got:
                yield case, got[0]


def answers(command, pairs) -> tuple[list[str], int]:
    """One line per (problem, certificate) pair, and the exit status."""
    with TemporaryDirectory() as folder:
        paths = []
        for i, pair in enumerate(pairs):
            for end, text in zip(("problem", "cert"), pair, strict=True):
                paths.append(Path(folder, f"{i}.{end}"))
                paths[-1].write_text(text)
        env = {"LEAN_PATH": ".build", **os.environ}
        done = subprocess.run([*command, *paths], cwd=HERE, env=env, capture_output=True, text=True)
    lines = done.stdout.splitlines()
    require(len(lines) == len(pairs), f"{len(lines)} answers for {len(pairs)} pairs\n{done.stderr}")
    return lines, done.returncode


def main() -> None:
    command = sys.argv[1:] or [".build/efficiency"]
    captures = list(emitted())
    chosen = list(selected())
    inputs, groups = {word: [] for word in CODES}, Counter()
    for case, bounds in captures + chosen:
        for group, raw, cert, true in attempts(case, bounds):
            word = "accept" if true else "reject"
            inputs[word].append((f"{case.name}, {group}, {raw.split('-')[0]}", (raw, cert)))
            groups[group, word] += 1
    require(captures and chosen and NEEDED <= groups.keys(), f"missing {NEEDED - groups.keys()}")
    extra = {key for key in groups.keys() - NEEDED if key[0] not in MIXED}
    require(not extra, f"the oracle contradicts {extra}")

    # Pairs with the same expected answer run together, so each exit status is also known.
    batches = [(word, found[i : i + 100]) for word, found in inputs.items() for i in range(0, len(found), 100)]
    wrong = []
    for word, batch in batches:
        lines, code = answers(command, [pair for _, pair in batch])
        wrong += [f"{name}: expected {word}, Lean printed {got}"
                  for (name, _), got in zip(batch, lines, strict=True) if got != word]
        if code != CODES[word]:
            wrong.append(f"{word}: exit status {code}, expected {CODES[word]}")
    require(not wrong, f"{len(wrong)} answers\n" + "\n".join(wrong[:20]))
    for (group, word), count in sorted(groups.items()):
        print(f"{group:22} {word:7} {count}")
    print(f"{len(captures)} compare_designs calls and {len(chosen)} other designs: all {groups.total()} answers "
          "from Lean match the exact oracle. D bounds were compared with the oracle only.")


if __name__ == "__main__":
    main()
