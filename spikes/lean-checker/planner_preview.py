"""Capture what `compare_designs` passes to `certificates.efficiency` and what it reports back.

records() yields one dictionary per certificate with bounds: name, design, pool, predictions, target,
existing, centers, model and efficiency, the object on the returned proposal. Rows are the binary64
values the certificate received, first rebuilt from the request, history and returned sheets alone.
controls(record) yields false copies that a verifier must reject. main() adds the exact oracle from
check_efficiency.py, the live callers and mutants of preview.py. --json prints records with n/d text.
"""

import json
import os
import pickle
import sys
import types
from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from itertools import combinations, product
from math import inf, nextafter
from pathlib import Path
from uuid import UUID

# The import requires a DSN. main() refuses every connection.
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg:///unused")

from app.kernel.refusals import Refusal
from app.schemas.design_planner import PlannerPreview, PlannerRequest
from app.services.design_planner import certificates, preview
from app.services.design_planner.snapshot import PlanningRow, PlanningSnapshot

IDS = [UUID(int=i) for i in range(1, 13)]
QUAD, PAIRS = "full_quadratic", "two_factor_interactions"
BOUNDS = ("d_efficiency_lower_bound", "i_efficiency_lower_bound", "c_efficiency_lower_bound")
TINY = "0.000000000000000001"


def ask(factors, count, low="-1", high="1", step=None, **extra):
    axes = [dict(factor_id=i, low=low, high=high, step=step) for i in IDS[:factors]]
    body = dict(factors=axes, count=count, capacity=128, noise=1, effect=1, term=IDS[:1])
    return PlannerRequest.model_validate(body | extra)


def history(settings, blocks, lost=(), pending=(), centers=()):
    """One numeric factor."""
    rows = tuple(
        PlanningRow(UUID(int=i + 101), (Decimal(v),), block, i in centers, i in pending, i in lost,
                    None if i in pending else UUID(int=i + 201))
        for i, (v, block) in enumerate(zip(settings, blocks, strict=True))
    )
    return PlanningSnapshot(len(rows), rows, "raw")


NEW, FOUR, MEASURED = PlanningSnapshot(), (-1, 1, -1, 1), dict(response_id=IDS[2])
A, B, C = (dict(MEASURED, block_label=label) for label in "ABC")
SQUARE = dict(model=QUAD, term=IDS[:1] * 2)


def cases():
    """Name, request and snapshot, adapted from the planner tests."""
    selected = dict(interaction_factor_ids=IDS[:2], term=IDS[:2][::-1])
    waiting = history([*FOUR, 1], [""] * 5, pending=(4,))
    yield "line", ask(1, 3), NEW
    yield "selected-pair", ask(2, 6, centers=2, model=PAIRS, **selected), NEW
    yield "all-pairs", ask(3, 9, centers=1, model=PAIRS, term=IDS[1:3]), NEW
    yield "spaced-centers", ask(3, 10, centers=2, placement="spaced"), NEW
    yield "definitive-screen", ask(4, 13, centers=1), NEW
    yield "box-behnken", ask(3, 15, centers=3, **SQUARE), NEW
    yield "decimal-range", ask(2, 11, "0.1", "0.7", centers=2, **SQUARE), NEW
    yield "odd-steps", ask(1, 5, "10000000000000000.1", "10000000000000000.4", "0.1", **SQUARE), NEW
    yield "quarter-points", ask(1, 6, centers=1, **SQUARE), NEW
    yield "prior+centers", ask(1, 4, centers=1, **A), history([*FOUR, 0, 0], "AAAAAA", (5,), (), (4, 5))
    for blocks in ("AABBBBBB", "BBBBAABB"):
        yield f"repair-{blocks}", ask(1, 2, **B), history([-1, 1] * 3 + [1, 1], blocks, (6, 7))
    yield "midpoint-repair", ask(1, 1, **A), history([*FOUR, 0], "AAAAA", (4,))
    yield "new-block", ask(1, 1, **B), history(FOUR, "AAAA")
    weeks = ["Week 2", "Week 2", "Week 10", "Week 10"]
    yield "third-block", ask(1, 4, centers=1, block_label="Week 11"), history(FOUR, weeks)
    yield "pending-excluded", ask(1, 2, **MEASURED), waiting
    yield "pending-counted", ask(1, 2), waiting
    yield "off-grid-loss", ask(1, 1, step="1", **A), history([-1, 1, TINY], "AAA", (2,))
    yield "off-grid-prior", ask(1, 2, step="1", **A), history([-1, 1, TINY], "AAA")
    yield "restored-block", ask(1, 2, **B), history(FOUR, "AABB", (2, 3))
    yield "one-setting", ask(1, 1, **A), history([1, 1], "AA")


def unbounded():
    """No certificate, or one that withholds its bounds."""
    yield "uncovered-block", ask(1, 2, **C), history(FOUR, "AABB", (2, 3))
    yield "pending-uncovered", ask(1, 1, **MEASURED), history([*FOUR, 0], [""] * 5, pending=(4,))
    yield "only-centers", ask(1, 1, centers=1, **A), history(FOUR, "AAAA")
    yield "endpoints-only", ask(1, 5, "0", "2", "1", **SQUARE), NEW
    yield "large-pool", ask(6, 32, "0", "3", "1", model=QUAD), NEW
    body = ask(1, 12).model_dump(exclude={"effect"}) | dict(contrast_size=2, term=[IDS[4], IDS[0]], model=PAIRS)
    body["categorical"] = dict(factor_id=IDS[4], levels=["A", "B", "C"], pair=["C", "A"])
    yield "mixed", PlannerRequest.model_validate(body), NEW


def refused():
    yield ask(1, 5, "0", "3", "1", centers=1), NEW, "center"
    yield ask(1, 2, capacity=4, reserve=1), history([-1, 1], "AA"), "capacity"
    yield ask(1, 2), history([-1, 1, 2], "AAA"), "factor ranges"


def tuples(matrix):
    return tuple(map(tuple, matrix.tolist()))


def capture(request, snapshot, module=preview):
    """The preview and each certificate call, copied before it runs."""
    calls, original = [], module.efficiency

    def spy(design, pool, predictions, target, existing, centers, model):
        call = dict(design=tuples(design), pool=tuples(pool), predictions=tuples(predictions),
                    target=target, existing=existing, centers=centers, model=model)
        calls.append((call, certificates.efficiency(design, pool, predictions, target, existing, centers, model)))
        return calls[-1][1]

    module.efficiency = spy
    try:
        return module.compare_designs(request, "v1", snapshot), calls
    finally:
        module.efficiency = original


def levels(axis, single):
    """Coded search levels of a quadratic axis."""
    low, high, step = Q(axis.low), Q(axis.high), axis.step and Q(axis.step)
    middle, stop = (low + high) / 2, (high - low) / step if step else 4
    inside = [low + j * (step or (high - low) / 4) for j in range(1, int(stop))]
    if not single and (step is None or middle in inside):
        return {-1.0, 0.0, 1.0}
    away = [v for v in inside if v != middle]
    near = min((abs(v - middle) for v in away), default=0)
    return {-1.0, 1.0} | {float((v - middle) / (high - middle)) for v in away if abs(v - middle) == near}


def rebuild(request, snapshot, result):
    """Yield each proposal, its certificate call by the planner contract and why none is due, if so."""
    axes, ids, f = request.factors, [a.factor_id for a in request.factors], len(request.factors)
    phase, chosen = request.block_label or "", sorted(map(ids.index, request.interaction_factor_ids))
    products = []
    if request.model != "main_effects":
        products += [tuple(chosen)] if chosen else combinations(range(f), 2)
    if request.model == QUAD:
        products += [(i, i) for i in range(f)]
    target = tuple(sorted(map(ids.index, request.term)))
    column = 1 + (target[0] if len(target) == 1 else f + products.index(target))
    kept = sorted((r.block, r.values) for r in snapshot.rows
                  if not r.missing and not (r.pending and request.response_id))
    marks = sorted({block for block, _ in kept} - {phase})

    def code(point):
        ends = [(Q(a.low), Q(a.high)) for a in axes]
        return tuple(float((2 * Q(v) - lo - hi) / (hi - lo)) for v, (lo, hi) in zip(point, ends, strict=True))

    def row(x, block=phase):
        return (1.0, *x, *(x[i] * x[j] for i, j in products), *(float(block == m) for m in marks))

    sheets = []
    for item in result.proposals:
        runs = sorted(item.runs, key=lambda r: r.standard_order)
        assert [r.standard_order for r in runs] == list(range(1, request.count + 1)), "run identities"
        assert all(list(r.settings) == ids for r in runs), "factor identities"
        k = request.count - request.centers
        assert [r.center for r in runs] == [False] * k + [True] * request.centers, "centers last"
        points = [tuple(map(Decimal, r.settings.values())) for r in runs]
        assert not any(any(code(p)) for p in points[k:]), "centers at the midpoint"
        sheets.append((item, points[:k], points[k:]))

    search = product(*(levels(a, f == 1) if request.model == QUAD else (-1.0, 1.0) for a in axes))
    offered = {code(p) for _, free, _ in sheets for p in free}
    pool = tuple(row(x) for x in sorted({x for x in search if any(x)} | offered))
    grid = list(product((-1.0, 1.0), repeat=f))
    if request.model == QUAD and f > 1:
        grid += [tuple(s * (i == j) for j in range(f)) for s in (1.0, -1.0) for i in range(f)]
    predictions = tuple(map(row, [*grid, (0.0,) * f]))
    prior, settings = tuple(row(code(v), b) for b, v in kept), {v for _, v in kept}
    planned = [r.values for r in snapshot.rows if not r.center]
    for item, free, centers in sheets:
        reason = None
        if {r.block for r in snapshot.rows} - {b for b, _ in kept} - {phase}:
            reason = "block without results"
        elif {r.values for r in snapshot.rows if r.pending} - settings - set(free + centers):
            reason = "pending setting"
        elif any(len(set(v)) < 2 for v in zip(*planned, *free)):
            reason = "constant factor"
        elif not free:
            reason = "no free runs"
        design = prior + tuple(row(code(p)) for p in free + centers)
        yield item, dict(design=design, pool=pool, predictions=predictions, target=column,
                         existing=len(prior), centers=len(centers), model=request.model), reason


def canonical(call):
    """A call up to the order of its free runs."""
    rows, first, last = call["design"], call["existing"], len(call["design"]) - call["centers"]
    return {**call, "design": (rows[:first], sorted(rows[first:last]), rows[last:])}


def associate(request, snapshot, result, calls):
    """Match calls to proposals by content. Return (call, output, keys) and rows without bounds."""
    if request.categorical:
        assert not calls and all(p.efficiency is None and p.mixed for p in result.proposals), "mixed bounds"
        return [], [(p.key, None, "mixed") for p in result.proposals]
    owners, bare = [[] for _ in calls], []
    known = [canonical(call) for call, _ in calls]
    for item, want, reason in rebuild(request, snapshot, result):
        found = [i for i, call in enumerate(known) if call == canonical(want)]
        assert not (found and reason), f"{item.key}: certificate despite {reason}"
        assert found or item.efficiency is None, f"{item.key}: no matching certificate"
        for i in found:
            assert calls[i][1] == item.efficiency, f"{item.key}: bounds of another certificate"
            owners[i].append(item.key)
        # The certificate saw the first sheet with this allocation, in standard order.
        assert not found or owners[found[0]][0] != item.key or calls[found[0]][0] == want, f"{item.key}: row order"
        if item.efficiency is None:
            bare.append((item.key, want, reason))
    assert all(owners), "certificate without a table row"
    heads = {(e.pool, e.pool_size, e.fixed_count, e.added_count) for p in result.proposals if (e := p.efficiency)}
    assert len(heads) <= 1, "shared table counts"
    return [(call, out, keys) for (call, out), keys in zip(calls, owners)], bare


def records():
    """Yield the certificates that carry bounds, after tying them to their table rows."""
    for name, request, snapshot in cases():
        result, calls = capture(request, snapshot)
        for call, _, keys in associate(request, snapshot, result, calls)[0]:
            bound = next(p.efficiency for p in result.proposals if p.key == keys[0])
            yield {"name": f"{name}/{'+'.join(keys)}", **call, "efficiency": bound}


def controls(record):
    """Raise one bound at a time to the next binary64, above the exact ratio."""
    for field in BOUNDS:
        bound = record["efficiency"]
        changed = bound.model_copy(update={field: nextafter(getattr(bound, field), inf)})
        yield {**record, "name": f"{record['name']}#{field[0]}+ulp", "efficiency": changed}


def text(record):
    out = {f: [[str(Q(v)) for v in row] for row in record[f]] for f in ("design", "pool", "predictions")}
    bound = record["efficiency"].model_dump()
    return record | out | {"efficiency": bound | {f: str(Q(bound[f])) for f in BOUNDS}}


def exact(call):
    from check_efficiency import Case, oracle

    return oracle(Case("preview", **call))


def verify(request, snapshot, module=preview, truth=exact):
    """Check one preview's structure and values. Return its result and a tally."""
    result, calls = capture(request, snapshot, module)
    bounded, bare = associate(request, snapshot, result, calls)
    tally = Counter(previews=1, certificates=len(calls), rows=len(result.proposals))
    for call, out, keys in bounded:
        want = truth(call)
        due = want and dict(zip(("pool", "pool_size", "fixed_count", "added_count", *BOUNDS), want.counts + want.lower))
        assert (out and out.model_dump()) == due, f"{keys}: values"
        if out:
            tally += Counter(bounded_certificates=1, bounded_rows=len(keys))
    for key, want, reason in bare:
        assert reason or truth(want) is None, f"{key}: missing bounds"
        tally[reason or "rank or size limit"] += 1
    wire = PlannerPreview.model_validate_json(result.model_dump_json())
    assert [p.efficiency for p in wire.proposals] == [p.efficiency for p in result.proposals], "wire"
    return result, tally


def callers(request, snapshot, result):
    """Run the preview route and adoption selection without their database readers."""
    from fastapi import Response

    from app.api.endpoints import experiment_planner as route
    from app.schemas.design_adoption import PlannerApply
    from app.services.design_planner.apply import _checked_selection

    route._prepare = lambda *_: ("v1", snapshot)
    served = route.preview_design.__wrapped__(None, Response(), IDS[0], request, None, None, None)
    assert served == result, "route"
    adopted = 0
    for item in result.proposals:
        def select(key=item.key, digest=result.digest):
            command = PlannerApply(request=request, key=key, digest=digest, reason="check")
            return _checked_selection(command, served, "v1", snapshot).proposal

        if item.full_rank():
            assert select() == item, "adopted sheet"
            adopted += 1
        for wrong in [dict(key="absent"), dict(digest=result.digest[::-1])]:
            try:
                select(**wrong)
            except Refusal:
                continue
            raise AssertionError(f"accepted {wrong}")
    return Counter(route_previews=1, adopted_rows=adopted)


# Name, text that must occur once in preview.py, replacement
S, POOL = ",\n" + " " * 24, "np.vstack((pool, _coded(request, offered)))"
CODE, PENDING = "zip(request.factors, point, strict=True)", "not row.pending or request.response_id is None"
MUTANTS = [
    ("swap fixed counts", f"len(prior){S}request.centers", f"request.centers{S}len(prior)"),
    ("drop reserved count", f"request.centers{S}", f"0{S}"),
    ("target off by one", f"column{S}", f"column - 1{S}"),
    ("pool omits offers", POOL, "pool"),
    ("pool gains origin", POOL, "np.vstack((pool, _coded(request, [*offered, center])))"),
    ("pool keeps repeats", f"np.unique({POOL}, axis=0)", POOL),
    ("lost block columns", "blocks.combined(", "blocks.additions("),
    ("centers first", "points.extend([center] * request.centers)", "points[:0] = [center] * request.centers"),
    ("cache ignores counts", "tuple(sorted(points))", "tuple(sorted(set(points)))"),
    ("cache returns the first", "= efficiencies[allocation]", "= next(iter(efficiencies.values()))"),
    ("bounds of the row above", "stats = bounds = ", "bounds = locals().get('bounds'); stats = "),
    ("count pending results", PENDING, "True"),
    ("ignore pending units", PENDING, "not row.pending"),
    ("count missing results", "if not row.missing and (", "if ("),
    ("unsorted prior blocks", "contributing = sorted(", "contributing = list("),
    ("wrong pool label", f"{S}request.model,", f"{S}'corners',"),
    ("bounds for centers only", "elif runs:", "else:"),
    ("reversed settings", CODE, CODE.replace("point", "point[::-1]")),
]
# Rewrites that keep the reported table.
NEUTRAL = [("no cache", "allocation not in efficiencies", "True"), ("unsorted offers", "offered = sorted(", "offered = list(")]
# By hand for M = diag(5, 4), H = diag(4, 4), k = 1; the screen's ratios are in test_design_planner_preview.py.
KNOWN = {"midpoint-repair/repair": "8/9 44/49 4/5", "definitive-screen/definitive_screening": "25/29 2505/2921 5/6"}


def memo(function):
    known = {}

    def call(*args):
        key = pickle.dumps(args)
        if key not in known:
            known[key] = function(*args)
        return known[key]

    return call


def build(name, old, new):
    source = Path(preview.__file__).read_text()
    assert source.count(old) == 1, f"stale mutant: {name}"
    module = types.ModuleType("mutant")
    exec(compile(source.replace(old, new), name, "exec"), module.__dict__)
    module.generate = preview.generate
    return module


def offline(event, _):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError(event)


def main():
    sys.addaudithook(offline)
    if "--json" in sys.argv:
        for record in records():
            print(json.dumps(text(record)))
        return
    # Mutants change neither the search nor the oracle.
    preview.generate = memo(preview.generate)
    seen, total, truth = list(cases()), Counter(), memo(exact)
    for name, request, snapshot in [*seen, *unbounded()]:
        result, tally = verify(request, snapshot, truth=truth)
        total += tally + callers(request, snapshot, result)
        if name == "only-centers":
            seen.append((name, request, snapshot))
    for request, snapshot, message in refused():
        try:
            capture(request, snapshot)
        except Refusal as error:
            assert message in str(error), str(error)
            total["refusals"] += 1
        else:
            raise AssertionError(message)
    print(dict(total))
    kept = list(records())
    for record in kept:
        bound = record["efficiency"]
        call = {k: v for k, v in record.items() if k not in ("name", "efficiency")}
        ratios = truth(call).exact
        for false, field, ratio in zip(controls(record), BOUNDS, ratios, strict=True):
            assert Q(getattr(bound, field)) <= ratio < Q(getattr(false["efficiency"], field)), record["name"]
        hand = KNOWN.pop(record["name"], None)
        assert hand is None or list(ratios) == list(map(Q, hand.split()))
        shape = [len(record[f]) for f in ("design", "pool", "predictions")]
        print(f"  {record['name']} p={len(record['pool'][0])} rows={shape}",
              f"fixed={record['existing']}+{record['centers']}", *(getattr(bound, f) for f in BOUNDS))
    assert not KNOWN
    print("records", len(kept), "false controls", 3 * len(kept))
    for name, old, new in NEUTRAL + MUTANTS:
        module, caught = build(name, old, new), None
        for case, request, snapshot in seen:
            try:
                verify(request, snapshot, module, truth)
            except Exception as error:
                caught = f"{case}: {type(error).__name__} {str(error).splitlines()[0]}"
                break
        assert bool(caught) == ((name, old, new) in MUTANTS), (name, caught)
        print(f"  {name:24}", caught or "accepted")
    print("mutants killed", len(MUTANTS), "neutral accepted", len(NEUTRAL))


if __name__ == "__main__":
    main()
