# Test-suite speed: measured floor and open experiments

This document records facts from the 2026-08-30 speed work (PR #626) that `AGENTS.md`
and the Makefile omit. That work cut `make ci` from 415 s to about 47 s.
`verification-commands.md` describes the commands and what each CI lane runs.
`AGENTS.md` gives the rules for the scale lane and draft PRs.

## Where the time goes

The measurements use the 12-core reference host with warm caches. The Docker Desktop
VM has 2 CPUs and 3.8 GiB.

- `make ci` takes 415 s in serial and 46-48 s when lanes run according to their dependencies.
  The integration lane forms the critical path. At full utilization, about 450 CPU-seconds
  of lane work over 12 cores takes 37 s. The database VM limit and scheduling delays
  account for the rest.
- `make ci-integration` takes about 36 s with 6 workers. Before the COPY and fsync changes,
  4, 6, and 8 workers took 49, 45, and 44 s, respectively. Adding workers stops saving time
  because the compose database runs in the 2-CPU VM at 160-195 % for the whole lane.
  The lane already runs near the VM's lower bound of about DB CPU / 2, or about 35 s.
  More pytest workers only queue.
- An integration run spends 112 s in the database. Measurement-layer inserts take 59 s.
  Per-row lineage trigger lookups take 21.6 s (1.6 M nested statements). Creating and
  dropping databases takes 21.5 s.

  Each of the 191 per-case `DROP DATABASE` commands forces a checkpoint. The development
  compose override and a workflow step therefore turn off `fsync`, `synchronous_commit`,
  and `full_page_writes` for disposable databases. The production compose file stays the
  same. The change improved the lane by 11 %.
- `make ci-scale` takes 100 s with the eight-run sandbox. The eight-run load fell from
  163 s to 33.5 s after revision `0005_planner_proof_lineage_triggers` and `app.db.bulk`
  COPY streaming.
- Vitest takes 21 s with 4 workers. It uses the node environment by default and
  `happy-dom` only for `.test.tsx` and 17 opted-in `.test.ts` files. The environment
  phase fell from 14.5 s to 9.9 s.

## Integration test time on hosted runners

The 2026-12-06 measurements use `ubuntu-24.04` (4 vCPU). The suite has 4,260 integration
cases and uses three xdist workers per job and the durability settings above.

- The suite takes about 4,200 worker-seconds. Test calls account for most of that time
  at 2,840 s. Setup takes 1,350 s and teardown takes 8 s. One job with two workers took
  39 minutes.
- Cloning takes 84 ms per case, or about 8 % of the suite. The steps take 10 ms to
  connect, 5 ms to terminate, 21 ms for `DROP DATABASE`, and 46 ms for
  `CREATE DATABASE ... TEMPLATE`. A tmpfs data directory or a pool of clones prepared
  in advance cannot reach the 10 % threshold below. CI uses neither option.
- Files take a median of 0.7 s per case. A tenth of them take under 0.18 s. File timings
  alone did not show which fixture costs repeated across the suite.
- CI therefore runs the suite in eight jobs and keeps each file whole.
  `backend/tests/ci_shards.py` balances the jobs using
  `backend/tests/integration-durations.json`. Each job spends about a minute on setup,
  mostly Graphviz.

## Alembic startup in migration tests

The 2026-12-06 hosted profile ran each integration shard serially under `cProfile`
(#460). The 592 calls to `tests/migration_fixtures.py::_alembic` took 806 s of wall
time, or 1.36 s per call. Each command started a Python interpreter and loaded Alembic
and the model modules. A full upgrade from the frozen baseline took about 4 s on the
same runner.

The shared fixture runs the commands in the pytest worker and reuses its imported
modules. It scopes the migration database URLs to each call and captures the
command's output and diagnostics. Alembic uses a fileless configuration so `env.py`
leaves pytest's root logging handlers in place.

With four local xdist workers, an eight-file migration selection took 59.14 s on
`origin/main`. Two runs with in-process commands took 29.12 s and 27.41 s. All
three runs passed 46 tests. A random six-file selection took 34.57 s on `origin/main`
and 24.97 s with in-process commands, with 21 tests passing in both runs. These are
wall times for the selected Make invocations.

## Query planning in the 200-second test

`test_sandbox_reset_bootstrap_cycle_preserves_identity_and_audit` took 117-838 s per
run. The load of 52,667 rows did not account for the long time. The query planner
made the curated-lineage constraint trigger's JOIN rescan `measurements_normalized`
whenever that table had no statistics. Every fresh clone lacked those statistics.
Bulk inserts ran at 767 rows/s. Updating `ts_utc` fired the trigger again for each row.

Revision 0005 fixed the production load path with two primary-key lookups. Triggers
fire on `UPDATE OF` lineage columns only. The revision preserves enforcement. The
semantic lifecycle test now runs on a two-run corpus from the same manifest adapter
(7.5 s). The test shares one assertion helper with the scale-marked eight-run case.

High variance for the same test means the cost comes from the environment, such as
planner state, cache, or contention. Before moving a slow test, profile by span and
identify the cause. Prefer a fix that also applies to the production path. Check
production privileges before choosing a workaround in the tests.

## Rejected, with reasons

- Vitest `pool: 'threads'` runs 10 % faster. One test fails with this setting.
- `CREATE DATABASE ... STRATEGY FILE_COPY` makes no difference. Both options take about 20 ms.
- Running `ANALYZE` from the application after bulk loads works locally. The production
  app role lacks the `ANALYZE` privilege, so the project uses the trigger fix in the schema.
- Vitest's built-in `related` mode returned nothing for a direct relative import, so
  `make test-changed` uses its own static import graphs (`scripts/test_changed.py`).

## Budget governance

Accept a speed change if it improves the median by at least 10 % or removes material
complexity. In either case, require p95 to stay the same or improve. Require the same
collected test count.
Record test counts beside durations so "faster" cannot mean "ran less".

## Next experiments, by expected payoff

### 1. Docker Desktop VM CPUs

Increase the VM's CPUs manually in Settings > Resources. With no code change, 4-6 CPUs
should bring the integration lane near 25 s and the gate near 40 s.
Rerun the same worker-count trials afterward.

### 2. Statement-level lineage triggers

Use transition tables for one set-based join per INSERT in place of 1.6 M nested lookups
per run. This changes the `DEFERRABLE` semantics that `contracts/workspace-ownership.md`
describes. No code uses those semantics (`SET CONSTRAINTS` appears nowhere in `backend/`).
The experiment needs a contract amendment first.

### 3. Transaction-backed fixture

Try a transaction-backed fixture for cases that can bind to one connection. On hosted
runners, clones take 8 % of the suite, so the fixture pays off only with other setup
savings. Keep clone isolation for multi-connection, DDL, and worker tests.

### 4. Vitest collection overhead

Module imports take 19 s per run. Reduce the amount of setup. Split the two largest
files (`compare-view` 4.7 s, `search-modal` 3.1 s). Use fake timers for the two 400 ms
debounce waits in `use-runs-filters`.

### 5. Unit lane CPU time

The unit lane uses 60 CPU-s for 1,546 cases. App import per worker and `TestClient`
construction account for most of the time. Profile collection.
