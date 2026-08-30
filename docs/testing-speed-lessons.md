# Why the test suite got 9× faster in an afternoon — general lessons

Written after the 2026-08-30 run that took fermPlot's warm `make ci` from 415 s to ~47 s
(PR #626). None of it needed new infrastructure. The lessons below are the transferable
ones; the fermPlot-specific record is in `testing-ci-speed-plan.md` → Implementation status.

## 1. The slowest test is a symptom, never the diagnosis

The plan's premise was "one 200-second test serialises the lane; move it out". That was
true and worth doing, but profiling *by span* first showed the test was not slow because it
loaded 52k rows — it was slow because a database trigger's JOIN was being planned as a full
rescan of a table that had no statistics yet. Fixing the trigger (a 60-line migration) made
the *production* load path 3.7× faster and turned a 117–838 s test into a 33 s one. Had I
moved the test first and stopped, the pathology would still be in production.

**Rule:** before moving, deleting or sharding a slow test, get a cumulative profile
(`cProfile`, `pg_stat_statements`, `--durations=0`) and name the mechanism. "It's big" is not
a mechanism. High variance (117–838 s for the same test) is a strong hint that the cost is
environmental — planner state, cache state, contention — rather than inherent.

## 2. Measure the thing you're about to change, with the cheapest possible experiment

Every accepted change had a ≤ 2-minute experiment behind it, run before writing any real
code:

| Question | Experiment | Answer |
| --- | --- | --- |
| Is the trigger stats-sensitive? | `ANALYZE` after the batch, re-time | 163 s → 46 s: yes |
| Is the driver the bottleneck? | 40k rows into a bare `LIKE` table, four strategies | COPY 4× faster than executemany… |
| …then why 767 rows/s on the real table? | same rows, real table | triggers/indexes, not the driver |
| Is per-test setup the clone? | time drop/create/terminate in a loop | 30 ms — no |
| Is it the first connection to a fresh DB? | time first vs second connect | 12 ms — no |
| Then what? | instrument the fixture, run 1 worker vs 6 | contention under 6 workers |
| Contention on what? | `docker stats` during the lane | DB pegged at 190 % of 2 vCPUs |
| Does fsync matter? | `ALTER SYSTEM SET fsync=off`, re-run, reset | −11 % |

Each answer either closed a hypothesis or opened the next one. Three rejections (threads
pool, `FILE_COPY`, app-side `ANALYZE`) cost minutes and prevented shipping things that
would not have worked or would not have worked in production.

**Rule:** the experiment must isolate one variable and be reversible. If it can't be done in
five minutes, find a smaller one first.

## 3. Serial pipelines sum; graphs take the max

The old `make ci` was six independent lanes run one after another: 415 s was a *sum*. The
same lanes as a dependency graph ran in 56 s — the *max* — before any lane got faster. This
is the single largest lever in most repos and it is pure orchestration: nothing about the
tests changes. Two things make it safe: one dependency preparation per ecosystem before any
lane starts (otherwise lanes install and uninstall each other's packages — which is exactly
what corrupted my first profiling run), and grouped per-lane logs so a failure is still
readable.

**Rule:** if your gate is a list of commands, draw the dependency graph. Most edges you
think exist don't.

## 4. Parallelism is only real if the shared resource has headroom

Four → six → eight pytest workers gave 49 → 45 → 44 s: a plateau. The reason was invisible
from Python: the compose database lived in a 2-CPU Docker Desktop VM and was saturated.
Adding workers past that point just queues them at the database. The next lever there is a
settings dialog, not code.

**Rule:** when scaling workers stops helping, find the shared resource (DB, disk, a VM's CPU
quota, a lock) and measure *its* utilisation before touching anything else.

## 5. Separate semantic coverage from volume coverage

The 52k-row lifecycle test was three tests in one: "does reset preserve identity and
audit?" (semantic), "does the shipped 8-run profile load?" (product), and "does it work at
production size?" (scale). The semantic contract runs on a two-run corpus built by the
*same* manifest adapter in 7.5 s on every change; the production-sized case still runs,
under `make ci-scale`, sharing one assertion helper so the two can never drift. Nothing was
deleted and nothing was moved "because it's slow" — it was moved because a smaller test
proves the same contract and the volume scenario got its own named home.

**Rule:** a scale test earns its place in the per-change gate only when no smaller
deterministic test proves the same contract. Write the small one first.

## 6. Stop paying twice

Next's production build re-ran ESLint and TypeScript that a separate lane had just run.
The fix was to make the standalone lane authoritative, disable the build's repeat pass only
when invoked from the gate after that lane passed, and pin the dependency with a contract
test. Same pattern: three `uv sync` variants across lanes → one union sync; an up-front
`alembic upgrade` that every worker's template build already performed → removed; `uvx
ruff` resolving its own version → pinned lint group.

**Rule:** list every check the gate runs and ask "what other step already proves this?".
Duplicates hide because each one is individually reasonable.

## 7. Make time visible first, so every step can be judged

A 40-line stdlib timing wrapper that appends one JSON line per lane, plus `report` for
p50/p95, was the first thing written. Every later decision quotes those records; the
accept/reject bar (≥ 10 % median, no p95 regression, inventory unchanged) could be applied
mechanically. The test-count check caught a mistake I would otherwise have missed
(a run that looked faster because a sync had removed packages mid-run).

**Rule:** instrument before optimising; record test counts beside durations so "faster"
can't mean "ran less".

## 8. Fix the production path, not the test

Three of the wins (planner-proof triggers, `COPY` bulk inserts, column-scoped `UPDATE OF`
triggers) are product changes that happen to make tests faster. Test-only workarounds
(`ANALYZE` from the test harness, smaller fixtures for the scale case) were available and
would have looked identical on the scoreboard, but the app role in production can't
`ANALYZE`, and the pathology would have shipped.

**Rule:** when a test is slow because the code under test is slow, prefer the fix that
users get too. Check the production privileges/environment before choosing a test-side
workaround.

## 9. Keep the inner loop and the merge gate as different tools

`make test-changed` selects tests from a static import graph in ~1.5 s and fails open to
the owning lane for anything it can't classify. It is deliberately *not* merge evidence;
`make ci` stays exhaustive. Conflating the two is how impact selection becomes untrusted.
(Vitest's built-in `related` mode returned nothing for a direct relative import — verify
third-party impact tools against a case you know the answer to before trusting them.)

## 10. Write down the floor and why, so the next person doesn't stop early

The plan's "anti-premature-ceiling" rule was the right instinct: at 56 s the obvious story
was "integration is the critical path, done". Decomposing it (setup vs call, DB time by
statement family, VM CPU) found three more wins and a precise, *external* floor. The plan
doc now carries the lower-bound model and the next five experiments ranked by payoff.

**Rule:** a stopping point is a measured lower bound plus the rejected alternatives, not a
feeling of diminishing returns.

## Order of operations that worked

1. Instrument (timing records + test counts).
2. Profile the single worst item by span; name the mechanism; fix the mechanism.
3. Split semantics from volume; give volume a named lane.
4. Turn the serial list into a graph with one env prep per ecosystem.
5. Raise worker counts with a measured grid; stop at the plateau and find its cause.
6. Remove duplicated checks and redundant setup.
7. Attack the shared resource (durability settings, bulk path, clone cost).
8. Add the inner loop last, once the full gate is trustworthy and fast.
9. Recompute the floor; write the next experiments down.
