# Test-suite speed: measured floor and open experiments

Facts from the 2026-08-30 speed work (PR #626, `make ci` 415 s to about 47 s) that
`AGENTS.md` and the Makefile do not carry. Commands and lane semantics are in
`verification-commands.md`; the rules (scale lane, draft-PR loop) are in `AGENTS.md`.

## Where the time goes

Measured on the 12-core reference host with warm caches, Docker Desktop VM at 2 CPUs
and 3.8 GiB.

- `make ci`: 415 s as a serial list, 46-48 s as the lane graph. The critical path is
  the integration lane. About 450 CPU-seconds of lane work over 12 cores is 37 s if
  perfectly packed; the rest is the database VM ceiling and scheduling slack.
- `make ci-integration`: about 36 s with 6 workers. 4, 6 and 8 workers gave 49, 45 and
  44 s before the COPY and fsync changes: a plateau, because the compose database runs
  in the 2-CPU VM and sits at 160-195 % for the whole lane. Floor on this VM is about
  DB CPU / 2, about 35 s, which is where the lane is. More pytest workers only queue.
- Database time per integration run is 112 s: measurement-layer inserts 59 s, per-row
  lineage trigger lookups 21.6 s (1.6 M nested statements), create/drop database
  21.5 s. Each of the 191 per-case `DROP DATABASE`s forces a checkpoint, so disposable
  databases run with `fsync`, `synchronous_commit` and `full_page_writes` off (dev
  compose override plus a workflow step; the production compose file is untouched).
  That was worth 11 % on the lane.
- `make ci-scale` (eight-run sandbox): 100 s. The eight-run load went 163 s to 33.5 s
  after revision `0005_planner_proof_lineage_triggers` and `app.db.bulk` COPY streaming.
- Vitest: 21 s with 4 workers; node environment by default, `happy-dom` only for
  `.test.tsx` and 17 opted-in `.test.ts` files (environment phase 14.5 s to 9.9 s).

## Hosted runners: the integration suite is test work, not clones

Measured 2026-12-06 on `ubuntu-24.04` (4 vCPU) with 4,260 integration cases, three
xdist workers per job and the durability settings above.

- The suite is about 4,200 worker-seconds: 2,840 s in test calls, 1,350 s in setup,
  8 s in teardown. One job with two workers took 39 minutes.
- The per-case clone is 84 ms (connect 10, terminate 5, `DROP DATABASE` 21,
  `CREATE DATABASE ... TEMPLATE` 46), about 8 % of the suite. A tmpfs data directory or
  a pool of clones made ahead cannot pass the 10 % bar below, so neither is used.
- Files cost a median 0.7 s per case and a tenth of them under 0.18 s. File timings
  alone did not show which fixture costs repeated across the suite.
- CI therefore runs the suite as eight jobs of whole files, balanced on
  `backend/tests/integration-durations.json` by `backend/tests/ci_shards.py`. Each job
  spends about a minute on setup, mostly Graphviz.

## Alembic startup in migration tests

In the 2026-12-06 hosted profile (each integration shard run serially under `cProfile`,
#460), 592 calls to `tests/migration_fixtures.py::_alembic` took 806 s of wall time,
or 1.36 s per call. Each command started a Python interpreter and loaded Alembic and
the model modules. A full upgrade from the frozen baseline took about 4 s on the same
runner.

The shared fixture runs the commands in the pytest worker and reuses its imported
modules. It scopes the migration database URLs to each call and captures the
command's output and diagnostics. Alembic uses a fileless configuration so `env.py`
leaves pytest's root logging handlers in place.

With four local xdist workers, an eight-file migration selection took 59.14 s on
`origin/main`. Two runs with in-process commands took 29.12 s and 27.41 s. All
three runs passed 46 tests. A random six-file selection took 34.57 s on `origin/main`
and 24.97 s with in-process commands, with 21 tests passing in both runs. These are
wall times for the selected Make invocations.

## The 200-second test was planner-bound, not volume-bound

`test_sandbox_reset_bootstrap_cycle_preserves_identity_and_audit` took 117-838 s per
run, not because it loads 52,667 rows but because the curated-lineage constraint
trigger's JOIN was planned as a rescan of `measurements_normalized` whenever that table
had no statistics (every fresh clone). Bulk inserts ran at 767 rows/s and the `ts_utc`
restamp re-fired the trigger per row. Revision 0005 (two primary-key lookups; triggers
fire on `UPDATE OF` lineage columns only) fixed the production load path with unchanged
enforcement. The semantic lifecycle test now runs on a two-run corpus built by the same
manifest adapter (7.5 s) and shares one assertion helper with the scale-marked
eight-run case.

High variance for the same test means the cost is environmental (planner state,
cache, contention), not inherent. Profile by span and name the mechanism before moving
a slow test. Prefer a fix the production path gets too, and check production
privileges before choosing a test-side workaround.

## Rejected, with reasons

- Vitest `pool: 'threads'`: 10 % faster, but one test fails under it.
- `CREATE DATABASE ... STRATEGY FILE_COPY`: no difference, about 20 ms either way.
- Application-side `ANALYZE` after bulk loads: works locally, but the production app
  role has no `ANALYZE` privilege, so the schema-side trigger fix was chosen.
- Vitest's built-in `related` mode: returned nothing for a direct relative import, so
  `make test-changed` uses its own static import graphs (`scripts/test_changed.py`).

## Budget governance

A speed change is accepted when the median improves by at least 10 % (or it removes
material complexity), p95 does not regress, and the collected test count is unchanged.
Record test counts beside durations so "faster" cannot mean "ran less".

## Next experiments, by expected payoff

1. More CPUs for the Docker Desktop VM (Settings > Resources, a human setting). 4-6
   should put the integration lane near 25 s and the gate near 40 s with no code
   change. Re-run the worker grid afterwards.
2. Statement-level lineage triggers with transition tables: one set-based join per
   INSERT instead of 1.6 M nested lookups per run. This changes `DEFERRABLE` semantics
   that no code uses (`SET CONSTRAINTS` appears nowhere in `backend/`) but that
   `contracts/workspace-ownership.md` describes, so it needs a contract amendment first.
3. A transaction-backed fixture for cases that can bind to one connection. On hosted
   runners clones are 8 % of the suite, so this pays only together with other setup
   savings. Keep clone isolation for multi-connection, DDL and worker tests.
4. Vitest collection overhead (19 s of module import per run): smaller setup surface,
   split the two largest files (`compare-view` 4.7 s, `search-modal` 3.1 s), fake timers
   for the two 400 ms debounce waits in `use-runs-filters`.
5. Unit lane CPU (60 CPU-s for 1,546 cases): app import per worker and `TestClient`
   construction dominate; profile collection.
