"""Compare the shipped covariance check with the Lean checker on the same exact matrices.

python replay_covariance.py [checker command ...]

The default command is `lean --run CovarianceMain.lean`, which needs the modules that file imports
in .build. Expected answers come from check_covariance.Reference and the shipped function, never
from Lean. Exit status 1 means that some answer differed.
"""

import math
import os
import subprocess
import sys
from collections import Counter
from fractions import Fraction as F
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from check_covariance import QUAD, Reference, cases, collinear, designs, fixtures, lean_text, shipped

HERE = Path(__file__).resolve().parent
CAP = F(1, 10**8)
CODES = {"verified": 0, "understated": 2, "over-cap": 3, "malformed": 4}


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAILED {message}")


def tokens(x, u, claim) -> str:
    entries = chain(chain.from_iterable(x), chain.from_iterable(u))
    return " ".join(map(str, ("covariance-check-v1", len(x), len(u), *entries, claim)))


def below(error: F) -> F:
    return F(error.numerator - 1, error.denominator)


class Replay:
    """Inputs for Lean, each with the full line that Lean must print."""

    def __init__(self):
        self.inputs = {word: [] for word in CODES}
        self.groups = Counter()

    def add(self, group, name, text, word, error=None):
        line = word if error is None else f"{word} {error}"
        self.inputs[word].append((f"{group}: {name}", text, line))
        self.groups[group, word] += 1

    def claim(self, group, name, x, u, error, claim):
        word = "understated" if claim < error else "over-cap" if claim > CAP else "verified"
        self.add(group, name, tokens(x, u, claim), word, error)

    def run(self, command):
        env = {"LEAN_PATH": ".build", **os.environ}
        wrong = []
        for word, inputs in self.inputs.items():
            with TemporaryDirectory() as folder:
                paths = [Path(folder, str(i)) for i in range(len(inputs))]
                for path, (_, text, _) in zip(paths, inputs, strict=True):
                    path.write_text(text)
                done = subprocess.run([*command, *paths], cwd=HERE, env=env, capture_output=True, text=True)
            lines = done.stdout.splitlines()
            require(len(lines) == len(inputs), f"{word}: {len(lines)} answers for {len(inputs)} inputs\n{done.stderr}")
            wrong += [f"{name}: expected {want}, Lean printed {got}"
                      for (name, _, want), got in zip(inputs, lines, strict=True) if got != want]
            if done.returncode != CODES[word]:
                wrong.append(f"{word}: exit status {done.returncode}, expected {CODES[word]}")
        require(not wrong, f"{len(wrong)} answers\n" + "\n".join(wrong[:20]))


def agree(name, x, u, value, rank_policy=False) -> Reference:
    """The shipped value is the exact error, or None for an error over the cap or the rank rule."""
    ref = Reference(x, u)
    withheld = ref.epsilon > CAP or (rank_policy and value is None)
    require(value == (None if withheld else ref.epsilon), f"{name}: shipped {value}, exact {ref.epsilon}")
    return ref


def fixture_claims(replay) -> list[str]:
    """Replay every fixture. Return those the shipped rank rule withholds although Lean accepts."""
    policy = []
    for (name, x, u, *_), f in zip(cases(), fixtures(), strict=True):
        error, value = F(f["epsilon"]), shipped(x, u)[1]
        require(name == f["id"] and F(f["limit"]) == CAP, f"{name}: fixture identity or limit")
        require((None if value is None else str(value)) == f["shipped"], f"{name}: shipped value changed")
        ref = agree(name, x, u, value, f["reason"] == "rank_policy")
        require(ref.epsilon == error, f"{name}: fixture error")
        if value is None and error <= CAP:
            policy.append(name)
        claims = {"exact claim": error if value is None else value, "one unit below": F(f["understated"]),
                  "claims the cap": CAP, "just over the cap": CAP + F(1, 10**30)}
        for kind, claim in claims.items():
            replay.claim(kind, name, f["X"], f["U"], error, claim)
    require(policy == ["rank_policy_withheld"], f"rank rule withheld {policy}")
    return policy


def one_step_changes(replay):
    """Move one binary64 entry to its neighbor and replay both the old and the new error."""
    for name, x, u, _, reason in cases():
        old = Reference(x, u).epsilon
        places = [(0, 0, j) for j in range(len(u))]
        places += [(1, i, j) for i in range(len(u)) for j in range(len(u)) if u[i, j]]
        for which, i, j in places:
            for toward in (-math.inf, math.inf):
                pair = [x.copy(), u.copy()]
                pair[which][i, j] = math.nextafter(float(pair[which][i, j]), toward)
                label = f"{name} {'XU'[which]}[{i},{j}] toward {toward}"
                ref = agree(label, *pair, shipped(*pair)[1], reason == "rank_policy")
                replay.claim("changed entry, old claim", label, ref.x, ref.u, ref.epsilon, old)
                replay.claim("changed entry, new claim", label, ref.x, ref.u, ref.epsilon, ref.epsilon)


def real_fits(replay):
    """Replay the factor that the shipped class computes on this machine."""
    xs = [QUAD, *(collinear(k) for k in (0, 8, 16, 24, 25)), *designs(np.random.default_rng(1224))]
    for i, x in enumerate(xs):
        fit, value = shipped(x)
        ref = agree(f"design {i}", x, fit.r_inv, value)
        for claim in (ref.epsilon if value is None else value, below(ref.epsilon)):
            group = "real QR, exact claim" if claim == ref.epsilon else "real QR, one unit below"
            replay.claim(group, f"design {i}", ref.x, ref.u, ref.epsilon, claim)


def malformed(replay):
    """No input text may choose the cap or the answer, or be read as a smaller problem."""
    for f in fixtures():
        if f["id"] not in ("exact", "zero_factor", "coupled_withheld"):
            continue
        good = tokens(f["X"], f["U"], f["epsilon"]).split()
        head, n, p, *entries, claim = good
        loose = {**f, "limit": "1000", "expected": "accept", "reason": "within_limit"}
        for name, text in {
            "fixture text": lean_text(f),
            "fixture text with a loose limit": lean_text(loose),
            "limit after the claim": [*good, "1000"],
            "limit and verdict after the claim": [*good, "1000", "accept", "within_limit"],
            "missing claim": good[:-1],
            "missing entry": [head, n, p, *entries[1:], claim],
            "fewer rows": [head, int(n) - 1, p, *entries, claim],
            "swapped sizes": [head, p, n, *entries, claim],
            "no columns": [head, n, 0, *entries, claim],
            "zero denominator": [*good[:-1], "1/0"],
            "decimal claim": [*good[:-1], "1e-9"],
            "not a number": [head, n, p, "nan", *entries[1:], claim],
            "empty": "",
        }.items():
            text = text if isinstance(text, str) else " ".join(map(str, text))
            replay.add("malformed", f"{f['id']}, {name}", text, "malformed")


def main() -> None:
    replay = Replay()
    policy = fixture_claims(replay)
    one_step_changes(replay)
    real_fits(replay)
    malformed(replay)
    for word, inputs in replay.inputs.items():
        require(inputs, f"no input expects {word}")
    for needed in (("changed entry, old claim", "understated"), ("real QR, exact claim", "verified"),
                   ("real QR, exact claim", "over-cap")):
        require(replay.groups[needed], f"no case for {needed}")
    replay.run(sys.argv[1:] or ["lean", "--run", "CovarianceMain.lean"])
    for (group, word), count in replay.groups.items():
        print(f"{group:28} {word:12} {count}")
    print(f"withheld by the shipped rank rule, verified by Lean: {', '.join(policy)}")
    print(f"all {replay.groups.total()} answers from Lean match the exact reference and the shipped values")


if __name__ == "__main__":
    main()
