"""Tie all three efficiency bounds on a returned preview to the same allocation.

The preview generator verifies each proposal against an independent expansion of the request.
D uses literal Lean proofs. The native I and c verifier takes the exact binary64 rows.
"""

import sys
from math import inf, nextafter

from check_efficiency import Case, oracle
from planner_preview import BOUNDS, offline, records
from replay_determinant import check, rational, request, run_kernel, witness
from replay_efficiency import KINDS, answers, proved, require


def replay(batch, start):
    proofs = ["namespace Planner"]
    claims = set()
    pairs = {True: [], False: []}
    for index, record in enumerate(batch, start):
        case = Case(**{k: v for k, v in record.items() if k != "efficiency"})
        result = record["efficiency"]
        bounds = tuple(getattr(result, key) for key in BOUNDS)
        reported = (result.pool, result.pool_size, result.fixed_count, result.added_count)
        exact = oracle(case)
        require(exact and exact.counts == reported and exact.lower == bounds, case.name)
        for kind, at in KINDS.items():
            bound = bounds[at]
            for value, valid in ((bound, True), (nextafter(bound, inf), False)):
                raw, proof, correct = proved(case, kind, value)
                require(correct == valid, f"{case.name} {kind} {value}")
                pairs[valid].append((raw, proof))

        table, claim = f"table{index}", f"confirmed{index}"
        using = witness(case)
        told = dict(fixed=result.fixed_count, added=result.added_count, pool_size=result.pool_size,
                    bound=bounds[0])
        yes = check(table, table, told, using)
        no = check(table, table, told | dict(bound=nextafter(bounds[0], inf)), using)
        q, d = rational(exact.exact[0]), rational(bounds[0])
        proofs.extend([
            f"def {table} : Request := {request(case)}",
            f"theorem {claim} : {table}.fraction = some {q} ∧ Down {q} {d} ∧ {table}.Bounds {d} :=",
            f"  Receipt.replay (show {yes} = true by decide +kernel)",
            f"    (show {table}.ratio {using} = {q} by decide +kernel)",
            f"#print axioms {claim}",
            f"example : {no} = false := by decide +kernel",
        ])
        claims.add(claim)
    for accepted, inputs in pairs.items():
        lines, code = answers([".build/efficiency"], inputs)
        expected = "accept" if accepted else "reject"
        require(code == (0 if accepted else 2) and all(r == expected for r in lines),
                f"I/c batch {start}, expected {expected}, received {lines} with status {code}")
    run_kernel("\n".join([*proofs, "end Planner", ""]), claims)


if __name__ == "__main__":
    sys.addaudithook(offline)
    calls = list(records())
    require(calls, "no preview certificates were emitted")
    for i in range(0, len(calls), 6):
        replay(calls[i:i + 6], i)
    print(f"{len(calls)} preview certificates verified for D, I and c, "
          f"{3 * len(calls)} increases by one binary64 step rejected")
