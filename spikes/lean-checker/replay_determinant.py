"""Replay production D bounds through the Lean kernel, then forged versions of the same receipts.

The requests are the calls preview.py makes in check_efficiency.captured(). Each becomes a literal
`Request`, and the returned counts and D bound a `Receipt`. The kernel decides `Receipt.accepts`,
so a passing replay proves `Receipt.replay` for that receipt, with the exact fraction from the
independent oracle. Usage: replay_determinant.py. LEAN names the compiler.
"""

import os
import resource
import shlex
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from fractions import Fraction as Q
from math import gcd, inf, nextafter

import numpy as np
from check_efficiency import MUTANTS, Case, below, build, captured, cases, oracle, row, run

from app.services.design_planner import certificates
from app.services.exact_design import adjugate

FIELDS = ("fixed", "added", "pool_size", "bound")


def exact_rows(case):
    """Integer design and pool rows with a common binary scale, checked entry by entry."""
    rows = case.design + case.pool
    scale = max(v.as_integer_ratio()[1] for r in rows for v in r).bit_length() - 1
    whole = [[int(Q(v) * 2**scale) for v in r] for r in rows]
    assert all(Q(m, 2**scale) == Q(v) for a, b in zip(whole, rows, strict=True) for m, v in zip(a, b, strict=True))
    return scale, whole[: len(case.design)], whole[len(case.design) :]


def request(case):
    scale, design, pool = exact_rows(case)
    width = len(case.design[0])
    return f"⟨{width}, {case.existing}, {case.centers}, {scale}, {design}, {pool}⟩"


def answer(case):
    """What production returned: fixed runs, added runs, pool size and the D bound."""
    got = run(certificates.efficiency, case)
    assert isinstance(got, tuple), (case.name, got)
    (bound, *_), (_, size, fixed, added) = got
    return dict(zip(FIELDS, (fixed, added, size, bound), strict=True))


def witness(case, extra=0):
    """An integer multiple of the inverse Gram matrix. Lean checks it by multiplication.

    A nonzero `extra` spoils the multiplier and raises the bound it implies.
    """
    rows = np.array(exact_rows(case)[1], dtype=object)
    found = adjugate(rows.T @ rows)
    if found is None:
        return "[] 1"
    adj, det = found
    g = gcd(det, *adj.flat)
    return f"{(adj // g).tolist()} {det // g + extra}"


def rational(value):
    n, d = value.as_integer_ratio()
    return f"(({n} : ℚ) / {d})"


def check(asked, copied, told, using):
    """The `accepts` call for request `asked` and a receipt that copies request `copied`."""
    counts = ", ".join(str(told[f]) for f in FIELDS[:3])
    return f"Receipt.accepts {asked} ⟨{copied}, {counts}, {rational(told['bound'])}⟩ {using}"


def without(case, part, index):
    rows = getattr(case, part)
    return replace(case, **{part: rows[:index] + rows[index + 1 :]})


def forgeries(real, told):
    """Yield (kind, check) for receipts Lean must reject, one defect each."""
    for i, (c, t) in enumerate(zip(real, told, strict=True)):
        name, using = f"q{i}", witness(c)
        yield "one ulp up", check(name, name, t | dict(bound=nextafter(t["bound"], inf)), using)
        yield "one ulp down", check(name, name, t | dict(bound=nextafter(t["bound"], 0.0)), using)
        last = len(c.design) - c.centers
        spots = [("free run", last - 1), ("prior row", 0), ("center", last)]
        for label, index in spots[: 3 if c.centers else 2]:
            if label == "prior row" and not c.existing:
                continue
            short = without(c, "design", index)
            if label == "prior row":
                short = replace(short, existing=c.existing - 1)
            if label == "center":
                short = replace(short, centers=c.centers - 1)
            yield f"{label} dropped from receipt", check(name, request(short), t, using)
            # The copies agree here, so the returned counts must expose the missing row.
            yield f"{label} dropped from both", check(request(short), request(short), t, witness(short))
        thin = without(c, "pool", 0)
        yield "pool row dropped from receipt", check(name, request(thin), t, using)
        yield "pool row dropped from both", check(request(thin), request(thin), t, using)
        missing = without(c, "pool", c.pool.index(c.parts()[1][0]))
        size = t | dict(pool_size=t["pool_size"] - 1)
        yield "pool lacks a chosen run", check(request(missing), request(missing), size, using)
        false = witness(c, 1)
        det = int(using.split()[-1])
        raised = t | dict(bound=below(oracle(c).exact[0] * Q(det + 1, det)))
        yield "raised bound, matching witness", check(name, name, raised, false)
        if c.centers:
            loose = replace(c, centers=0)
            swap = t | dict(fixed=t["fixed"] - c.centers, added=t["added"] + c.centers)
            yield "centers relabeled free", check(name, request(loose), swap, using)
        if c.existing:
            loose = replace(c, existing=0)
            swap = t | dict(fixed=t["fixed"] - c.existing, added=t["added"] + c.existing)
            yield "prior rows relabeled free", check(name, request(loose), swap, using)
        for j, other in enumerate(told):
            if i != j and other == t:  # Same counts and same bound, for a different design.
                yield "stale receipt, equal answer", check(name, f"q{j}", other, using)
        yield "stale receipt", check(name, f"q{(i - 1) % len(real)}", told[i - 1], using)


def mutated(real, told):
    """Yield the first D bound each broken production source returns that differs from the shipped one."""
    for mutant in MUTANTS:
        broken = build(*mutant)
        for i, (c, t) in enumerate(zip(real, told, strict=True)):
            got = run(broken, c)
            if isinstance(got, tuple) and got[0][0] != t["bound"]:
                yield f"mutant {mutant[0]}", check(f"q{i}", f"q{i}", t | dict(bound=got[0][0]), witness(c))
                break


def hand_cases():
    """Small cases for ties, subnormals, prior rows outside the pool and a determinant of 2^-106."""
    for c, expected in cases():
        runs = c.parts()[1]
        if expected and not c.name.startswith(("coded", "loose")) and len(c.design[0]) < 3 and set(runs) <= set(c.pool):
            yield c


def program(real):
    line = tuple(row((v,)) for v in (-1.0, 0.0, 1.0))
    flat = Case("flat", (line[2],) * 3, line, line, 1, 1, 1)
    assert run(certificates.efficiency, flat) is None
    accepted = [*real, *hand_cases()]
    out = ["", "namespace Planner"]
    out += [f"def q{i} : Request := {request(c)}" for i, c in enumerate(accepted)]
    for i, c in enumerate(accepted):
        told, using = answer(c), witness(c)
        value, exact = rational(told["bound"]), rational(oracle(c).exact[0])
        out.append(f"theorem replay{i} : q{i}.fraction = some {exact} ∧ Down {exact} {value} ∧")
        out.append(f"    q{i}.Bounds {value} :=")
        out.append(f"  Receipt.replay (show {check(f'q{i}', f'q{i}', told, using)} = true by decide +kernel)")
        out.append(f"    (show q{i}.ratio {using} = {exact} by decide +kernel)")
        out.append(f"#print axioms replay{i}")
    told = [answer(c) for c in real]
    bad = [*forgeries(real, told), *mutated(real, told)]
    out += [f"example : {text} = false := by decide +kernel" for _, text in bad]
    out.append(f"def flat : Request := {request(flat)}")
    out.append("theorem flat_rejected (R : Receipt) (G d) : R.accepts flat G d = false :=")
    out.append("  Receipt.singular_rejected (by decide +kernel) G d")
    out += ["#print axioms flat_rejected", "end Planner", ""]
    return "\n".join(out), len(accepted), Counter(kind for kind, _ in bad)


def run_kernel(text, wanted):
    command = [*shlex.split(os.environ.get("LEAN", "lean")), "-DwarningAsError=true", "--stdin"]
    done = subprocess.run(command, input="import DeterminantReplay\n" + text, capture_output=True, text=True)
    axioms = [line for line in done.stdout.splitlines() if "depends on axioms" in line]
    trusted = "[propext, Classical.choice, Quot.sound]"
    named = {line.split("'")[1].removeprefix("Planner.") for line in axioms if line.endswith(trusted)}
    if done.returncode or len(named) != len(axioms) or not wanted <= named:
        sys.exit(f"replay failed\n{done.stdout}{done.stderr}")


def main():
    real = captured()
    text, accepted, rejected = program(real)
    run_kernel(text, {f"replay{i}" for i in range(accepted)} | {"flat_rejected"})
    print(f"accepted {accepted}: {len(real)} captured requests and {accepted - len(real)} hand cases")
    print(f"rejected {rejected.total()} forged receipts and every receipt for a singular design")
    for kind, count in rejected.items():
        print(f"  {kind:32} {count:3}")
    print(f"Lean CPU time {resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime:.1f} s")


if __name__ == "__main__":
    main()
