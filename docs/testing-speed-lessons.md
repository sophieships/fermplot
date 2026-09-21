# Test-suite speed: measured floor and open experiments

Facts from the 2026-08-30 speed work (PR #626, `make ci` 415 s to about 47 s) that
`AGENTS.md` and the Makefile do not carry. Commands and lane semantics are in
`verification-commands.md`; the rules (scale lane, draft-PR loop) are in `AGENTS.md`.

## Where the time goes

Measured on the 12-core reference host with warm caches, Docker Desktop VM at 2 CPUs
and 3.8 GiB. Raw records: `.ci-timings/lanes.ndjson` (`make ci-timing-report`).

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
`make ci-timing-report` reports p50 and p95 per lane from `.ci-timings/lanes.ndjson`.
Record test counts beside durations so "faster" cannot mean "ran less".

## Hosted test evidence

The backend job publishes `ci-timings-<run-id>-<attempt>-backend` for 14 days,
including after test failures. It contains:

- `lanes.ndjson`: unit and integration wall time, outcome, exact source SHA, run
  attempt, invocation, runner name and environment, CPU count, worker count and
  JUnit counts. Cache persistence is recorded as unmeasured; it does not establish
  that a cache was warm.
- `unit.xml` and `integration.xml`: JUnit results with total per-test durations.
- `<lane>-phases.ndjson`: every setup, call and teardown, with test ID, worker,
  outcome and start/end timestamps. Reports are written as they arrive, so an
  interrupted suite retains completed phases even if JUnit could not finish.
- `<lane>-<worker>-collection.json`: collected, selected and deselected counts.
  Each worker collects the same suite; compare these counts, never sum them.
  JUnit counts include skipped tests and setup errors; call-phase records identify
  test bodies that actually executed.

`make ci-timing-report` separates cohorts by machine, workers, label, cache state
and workload. Use `scripts/ci_timing.py report --file <download>/lanes.ndjson` for
downloaded evidence, and `--commit <short-sha>` when comparing revisions. Sum of
test or phase durations is worker time; lane wall time measures the parallel run.

After a run completes, collect all job and step timings, including skipped and
failed jobs, without adding a job to the runner queue:

```bash
python3 scripts/ci_timing.py github-run \
  --repo sophieships/fermplot-redesign --run-id <id> --attempt <attempt> \
  > .ci-timings/github-run.json
```

This uses the authenticated `gh` CLI. Queue time is the API job creation-to-start
interval, including runner startup; execution time is start-to-completion. The
report includes final-gate queue time and attempt-to-gate completion separately.
Reruns use their own attempt start. Missing timestamps stay unknown, and skipped
jobs contribute no execution time. The report covers every job returned for that
attempt; it does not certify that the workflow selected the right tests.

Use the same source, test selection, workers and cache conditions for before/after
measurements. Record competing host work beside the results. Preserve the raw
evidence with a proposed optimization so reviewers can inspect test-count changes
and the slowest setup/call phases.

## Next experiments, by expected payoff

1. More CPUs for the Docker Desktop VM (Settings > Resources, a human setting). 4-6
   should put the integration lane near 25 s and the gate near 40 s with no code
   change. Re-run the worker grid afterwards.
2. Statement-level lineage triggers with transition tables: one set-based join per
   INSERT instead of 1.6 M nested lookups per run. This changes `DEFERRABLE` semantics
   that no code uses (`SET CONSTRAINTS` appears nowhere in `backend/`) but that
   `contracts/workspace-ownership.md` describes, so it needs a contract amendment first.
3. A transaction-backed fixture for cases that can bind to one connection (78 s of
   clone setup per run). Keep clone isolation for multi-connection, DDL and worker tests.
4. Vitest collection overhead (19 s of module import per run): smaller setup surface,
   split the two largest files (`compare-view` 4.7 s, `search-modal` 3.1 s), fake timers
   for the two 400 ms debounce waits in `use-runs-filters`.
5. Unit lane CPU (60 CPU-s for 1,546 cases): app import per worker and `TestClient`
   construction dominate; profile collection.
6. Hosted: restore a baseline once Actions minutes exist, then A/B the consolidated
   backend job against split unit/integration/security jobs. Split only if it cuts PR
   wall time by at least 20 % within the runner-minute budget.
