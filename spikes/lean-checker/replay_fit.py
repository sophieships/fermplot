"""Verify every claim of fit_records.records() with the compiled Lean checker.

python replay_fit.py [checker command ...]

The default command is `.build/fit-audit`. Records that share X, U, y, b and the factor error form
one input, so Lean checks each fit once. Every end sent to Lean is an exact fraction:

    residual  RSS(b) − E/(1 − ε), or zero if that is negative, to RSS(b) − E/(1 + ε)
    stored    q·b ± H/(1 − ε), the claim of the record
    refined   q·b + (Uᵀq)·(Uᵀg) ± εH/(1 − ε)

with E = ‖Uᵀg‖² and H² = ‖Uᵀq‖² E. A square root is rounded outward at 2⁻⁹⁶ of its size or finer.
Python computes the expected line, including the three numbers Lean prints, and checks every claim
against the exact optimum found by elimination. Exit status 1 means that some answer differed.
`verified` needs ε ≤ 1/10⁸, the limit of the application. `over-limit` means that the same bounds
are proved for some ε < 1 that the application does not accept, and it never counts as verified.
"""

import os
import subprocess
import sys
import time
from collections import Counter
from fractions import Fraction as F
from functools import cached_property
from math import isqrt
from pathlib import Path
from tempfile import TemporaryDirectory

import fit_records as fr

HERE = Path(__file__).resolve().parent
LIMIT = F(1, 10**8)
CODES = {"verified": 0, "over-limit": 2, "understated": 3, "unbounded": 4, "unproved-rss": 5,
         "unproved-queries": 6, "malformed": 7}
BITS = 96


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAILED {message}")


def root(square: F) -> tuple[F, F]:
    """Return (r, s) with r² ≥ square, and s one step below r with s² < square unless it is zero."""
    if not square:
        return F(0), F(0)
    size = square.numerator.bit_length() - square.denominator.bit_length()
    shift = max(0, BITS + 2 - size // 2)
    scaled = square * 4**shift
    whole = -(-scaled.numerator // scaled.denominator)
    up = isqrt(whole - 1) + 1
    r, s = F(up, 2**shift), F(up - 1, 2**shift)
    require(s * s < square <= r * r, "square root")
    return r, s


class Fit:
    """One stored fit with every query claimed for it."""

    def __init__(self, record: dict, names: list[str], queries: list[tuple]):
        self.names, self.queries = names, queries
        self.x, self.u, self.y, self.b = (record[k] for k in "XUyb")
        self.claim = record["epsilon"]
        self.name = "/".join(record["name"].split("/")[:2])
        self.error = fr.epsilon(self.x, self.u)
        self.head = " ".join(["fit-check-v1", str(len(self.x)), str(len(self.u)), *(
            " ".join(map(str, row)) for row in (*self.x, *self.u, self.y, self.b))])
        ut = tuple(zip(*self.u, strict=True))
        residual = fr.plus(self.y, fr.act(self.x, self.b), -1)
        self.rss = fr.dot(residual, residual)
        self.w = fr.act(ut, fr.act(tuple(zip(*self.x, strict=True)), residual))
        self.energy = fr.dot(self.w, self.w)
        self.ut = ut

    def text(self, residual, queries, claim=None) -> str:
        claim = self.claim if claim is None else claim
        ends = (" ".join(map(str, (*q, lo, hi))) for q, lo, hi in queries)
        return " ".join([self.head, *map(str, (claim, *residual, len(queries))), *ends])

    def line(self, word: str, which=()) -> str:
        return " ".join(map(str, (word, self.error, self.rss, self.energy, *which)))

    @cached_property
    def enclosures(self):
        """The residual ends, and (stored, refined, refined less one rounding step) by query."""
        a = 1 - self.claim
        low, high = max(F(0), self.rss - self.energy / a), self.rss - self.energy / (1 + self.claim)
        best, minimum = fr.optimum(self.x, self.y)
        require(low <= minimum <= high, f"{self.name}: exact residual outside its enclosure")
        rows = []
        for name, q in zip(self.names, self.queries, strict=True):
            z, value, at = fr.act(self.ut, q), fr.dot(q, self.b), fr.dot(q, best)
            product = fr.dot(z, z) * self.energy
            wide = root(product / a**2)[0]
            near, short = root(product * (self.claim / a) ** 2)
            center = value + fr.dot(z, self.w)
            stored, refined = (value - wide, value + wide), (center - near, center + near)
            require(all(lo <= at <= hi for lo, hi in (stored, refined)),
                    f"{name}: exact value outside its enclosure")
            # An exact factor leaves a point, which any inward step reverses.
            step = near - short or F(1, 2**BITS)
            rows.append((q, stored, refined, step))
        return (low, high), rows, best


class Replay:
    """Inputs for Lean by expected word, each with the full line Lean must print."""

    def __init__(self):
        self.inputs = {word: [] for word in CODES}
        self.groups = Counter()
        self.claims = Counter()

    def add(self, group, name, text, line):
        word = line.split()[0]
        self.inputs[word].append((f"{group}: {name}", text, line))
        self.groups[group, word] += 1

    def proved(self, fit: Fit, group: str) -> str:
        """Send both enclosures of every query and return the word Lean must print."""
        require(fit.error <= fit.claim < 1, f"{fit.name}: factor error {float(fit.claim)}")
        residual, rows, _ = fit.enclosures
        word = "verified" if fit.claim <= LIMIT else "over-limit"
        queries = [(q, *ends) for q, stored, refined, _ in rows for ends in (stored, refined)]
        self.add(group, fit.name, fit.text(residual, queries), fit.line(word))
        self.claims[group, word] += len(rows)
        return word

    def refused(self, fit: Fit):
        """Change one part of an accepted input at a time."""
        (low, high), rows, best = fit.enclosures
        queries = [(q, *refined) for q, _, refined, _ in rows]

        def add(group, word, *, residual=(low, high), queries=queries, claim=None, which=()):
            self.add(group, fit.name, fit.text(residual, queries, claim), fit.line(word, which))

        if fit.error:
            below = F(fit.error.numerator - 1, fit.error.denominator)
            add("factor error one unit below", "understated", claim=below)
        add("factor error claimed as 1", "unbounded", claim=F(1))
        step = (high or 1) / 2**200
        add("residual lower end raised", "unproved-rss", residual=(low + step, high))
        add("residual upper end lowered", "unproved-rss", residual=(low, high - step))
        every = range(len(rows))
        add("query lower ends raised", "unproved-queries", which=every,
            queries=[(q, lo + step, hi) for q, _, (lo, hi), step in rows])
        add("query upper ends lowered", "unproved-queries", which=every,
            queries=[(q, lo, hi - step) for q, _, (lo, hi), step in rows])

        # The exact value of the changed query leaves the ends, so refusal follows from soundness.
        j = max(range(len(best)), key=lambda j: abs(best[j]))
        i = len(rows) // 2
        q, lo, hi = queries[i]
        if abs(best[j]) > hi - lo:
            moved = (tuple(v + (k == j) for k, v in enumerate(q)), lo, hi)
            add("one wrong query in a batch", "unproved-queries", which=[i],
                queries=[*queries[:i], moved, *queries[i + 1:]])
            distance = best[j]
            add("one wrong value in a batch", "unproved-queries", which=[i],
                queries=[*queries[:i], (q, lo + distance, hi + distance), *queries[i + 1:]])

    def malformed(self, fit: Fit):
        residual, rows, _ = fit.enclosures
        good = fit.text(residual, [(q, *refined) for q, _, refined, _ in rows]).split()
        end = len(fit.head.split())
        for name, words in {
            "extra limit": [*good, "1000"], "missing end": good[:-1], "missing entry": good[:3] + good[4:],
            "wrong mode": ["fit-bounds-v1", *good[1:]], "no rows": [good[0], "0", *good[2:]],
            "no queries": [*good[: end + 3], "0"], "one query fewer":
                [*good[: end + 3], str(len(rows) + 1), *good[end + 4:]],
            "zero denominator": [*good[:end], "1/0", *good[end + 1:]],
            "decimal error": [*good[:end], "1e-9", *good[end + 1:]], "empty": [],
        }.items():
            self.add("malformed", name, " ".join(words), "malformed")

    def run(self, command) -> float:
        env, wrong, spent = {"LEAN_PATH": ".build", **os.environ}, [], 0.0
        for word, inputs in self.inputs.items():
            require(inputs, f"no input expects {word}")
            with TemporaryDirectory() as folder:
                paths = [Path(folder, str(i)) for i in range(len(inputs))]
                for path, (_, text, _) in zip(paths, inputs, strict=True):
                    path.write_text(text)
                start = time.perf_counter()
                done = subprocess.run([*command, *paths], cwd=HERE, env=env, capture_output=True, text=True)
                took = time.perf_counter() - start
            spent += took
            lines = done.stdout.splitlines()
            require(len(lines) == len(inputs),
                    f"{word}: {len(lines)} answers for {len(inputs)} inputs\n{done.stderr}")
            wrong += [f"{name}: expected {want[:200]}, Lean printed {got[:200]}"
                      for (name, _, want), got in zip(inputs, lines, strict=True) if got != want]
            if done.returncode != CODES[word]:
                wrong.append(f"{word}: exit status {done.returncode}, expected {CODES[word]}")
            print(f"{word:17} {len(inputs):5} inputs {took:8.2f} s in Lean", flush=True)
        require(not wrong, f"{len(wrong)} answers\n" + "\n".join(wrong[:20]))
        return spent


def grouped(records) -> list[Fit]:
    groups = {}
    for r in records:
        key = tuple(r[k] for k in ("X", "U", "y", "b", "epsilon"))
        record, names, queries = groups.setdefault(key, (r, [], []))
        names.append(r["name"])
        queries.append(r["q"])
    return [Fit(*group) for group in groups.values()]


def against_shipped(words: dict) -> list[str]:
    """Compare the words with the shipped decision.

    Return the fits it withholds although the factor error is within the limit. It also has rank and
    size rules, which Lean does not check.
    """
    withheld = []
    for name, fit, *_ in fr.fits()[0]:
        shipped = fr.prediction_covariance_error_bound(fit)
        word, error = words[fr.matrix(fit.x), fr.matrix(fit.r_inv)]
        if shipped is not None:
            require(shipped == error and word == "verified", f"{name}: shipped {shipped}, Lean {word}")
        elif word == "verified":
            withheld.append(name)
    return withheld


def reference_controls(replay: Replay):
    """Replay the controls of fit_records, then the same matrices with the honest factor error."""
    for record, must_fail in fr.controls():
        fit = Fit(record, [record["name"]], [record["q"]])
        require("epsilon" in must_fail, f"{fit.names}: expected answer unknown")
        word = "understated" if fit.claim < fit.error else "unbounded"
        require(word == "understated" or fit.claim >= 1, f"{fit.names}: factor error is honest")
        wide = 2**200
        text = fit.text((F(0), F(wide)), [(record["q"], F(-wide), F(wide))])
        replay.add("control of fit_records", record["name"], text, fit.line(word))
        if fit.error < 1:
            honest = Fit({**record, "epsilon": fit.error}, fit.names, fit.queries)
            replay.proved(honest, "control, honest factor error")


def main() -> None:
    start = time.perf_counter()
    replay, words, total = Replay(), {}, 0
    fits = grouped(fr.records())
    for fit in fits:
        words[fit.x, fit.u] = replay.proved(fit, "records"), fit.error
        total += len(fit.queries)
        replay.refused(fit)
    replay.malformed(min(fits, key=lambda fit: len(fit.head)))
    withheld = against_shipped(words)
    reference_controls(replay)
    took = time.perf_counter() - start
    print(f"{total} record claims in {len(fits)} fits, prepared in {took:.1f} s")
    spent = replay.run(sys.argv[1:] or [".build/fit-audit"])
    for (group, word), count in replay.groups.items():
        print(f"{group:29} {word:17} {count}")
    for (group, word), count in replay.claims.items():
        print(f"{group}: {count} queries {word}, each as the stored and as the refined enclosure")
    over = sorted({fit.name.split("/")[0] for fit in fits if fit.claim > LIMIT})
    print(f"over the application limit: {over}")
    print(f"verified by Lean, withheld by another shipped rule: {withheld or 'none'}")
    print(f"all {replay.groups.total()} answers match the exact reference; {spent:.2f} s in Lean")


if __name__ == "__main__":
    main()
