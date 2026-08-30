# Testing and CI speed hill-climbing plan

Status: contract and implementation plan. Phases 0–5 and the first Phase 6/7 steps are
implemented (see "Implementation status" at the end); the north-star phases remain open.

Baseline date: 2026-08-29 (America/Los_Angeles), commit `6c8b31d`.

## Executive decision

The fastest maintainable route is not a new build system and not broad test deletion. It is:

1. Remove the single acceptance-scale test that currently serializes the integration critical
   path, while preserving its semantics in the merge gate and its production-sized scenario in
   a named scale lane.
2. Use the parallelism already proven safe by local experiments: four pytest workers for the
   non-Postgres suite, four for the ordinary Postgres suite on a 12-core workstation, and four
   Vitest workers.
3. Turn the serial Make target list into a resource-bounded dependency graph, with one dependency
   preparation per ecosystem and independent lanes running concurrently.
4. Stop paying twice for the same frontend lint/type analysis and stop mutating the backend
   virtual environment from one dependency group to another.
5. Add safe, fail-open impact selection for the inner loop while retaining a complete, hermetic
   `make ci` as merge evidence.
6. Only after those wins, reduce database reset cost, tune hosted job topology, and consider
   infrastructure changes. Each step earns its place with A/B timings and reliability evidence.

The near-term target is a warm local full gate with p50 at or below 90 seconds and p95 at or below
120 seconds. Sixty seconds is the next milestone, **not the presumed floor**. The north-star is a
20–30-second warm full gate and a 2–5-second ordinary inner loop without reducing correctness
coverage. That north-star is deliberately more ambitious than a projection from today's lane
durations: it assumes the current partitioning, process startup, test environments, data volume,
and rerun policy can all change when evidence supports a simpler/faster design.
Even 20–30 seconds is a forcing target, not a declaration of optimality. Once reached, the next
target comes from the recomputed lower-bound model; fully content-addressed warm gates and ordinary
affected-test loops should be tested against a single-digit-second stretch goal.

### Anti-premature-ceiling principle

This program must not declare "diminishing returns" merely because the current slowest worker,
file, test, or setup stage dominates. A slowest worker is a description of the current partition,
not a physical lower bound. Before calling a floor, the owner MUST evaluate whether the critical
item can be:

- decomposed by behavior or data slice without reducing assertions;
- scheduled at test-item rather than file/lane granularity;
- made smaller by separating semantic coverage from volume coverage;
- made cheaper through a different fixture, transaction model, compiler/test environment, or
  product implementation;
- reused safely through a content-addressed artifact/result;
- started earlier, overlapped with independent work, or executed on another bounded worker; or
- removed as duplicate work after proving another check subsumes it.

"The slowest shard takes 25 seconds" is therefore an optimization prompt, not an answer. Splitting
a large spec by coherent responsibility can improve readability as well as scheduling; reducing
coverage is not the only way to split it. The program may stop only when a measured lower-bound
model shows the remaining time is dominated by genuinely indivisible work and the next experiment's
total engineering/operational cost exceeds its durable benefit. That conclusion must be written
down with the rejected alternatives and measurements.

## What was examined

The audit covered:

- `Makefile`, especially the public gates and their dependency/setup order;
- `.github/workflows/ci.yml`, including diff routing, job dependencies, service startup, caches,
  aggregation, and the explicit cost-versus-latency tradeoff in the backend job;
- `scripts/ci_changed.py` and its contract tests;
- backend pytest configuration, all 1,726 collected backend cases, markers, and
  `backend/tests/conftest.py` database isolation;
- `backend/app/db/test_database.py`, including per-worker migrated templates and per-case database
  cloning;
- frontend package scripts, Next configuration, TypeScript incremental state, Vitest worker
  limits, global setup, and all 122 Vitest files;
- the guarded two-pass acceptance runner and checked-in acceptance profile;
- recent CI-related git history and successful GitHub Actions step timings;
- recent local Codex session transcripts, analyzed independently by a subagent to estimate the
  share of model development time spent executing verification.

The worktree was clean before this document was added. The existing local `fermplot-db` container
was healthy on port 5532 and was used only through the repository's guarded disposable test
database commands.

## Measured baseline

### Current suite size and local timings

These are wall-clock observations on the current 12-logical-core development machine. They are
not yet a statistically complete benchmark; Phase 0 makes repeated measurement part of the
system.

| Lane | Current configuration | Observation | Important detail |
| --- | --- | ---: | --- |
| Backend non-Postgres pytest | serial | 44.44 s suite / 47.20 s `make ci-backend` | 1,535 passed; the Make target also ran ruff and model-docstring validation |
| Backend non-Postgres experiment | 4 xdist workers, `worksteal` | 15.54 s suite / 16.33 s process | Same 1,535 cases passed; 63% below the serial suite |
| Backend Postgres pytest | 2 xdist workers, `load` | 239.27 s suite / 243.42 s gate | 191 passed; includes guarded reset and migrations in gate wall time |
| Backend Postgres fast-path experiment | 4 workers, `worksteal`, one scale case deselected | 39.04 s suite / 42.10 s gate | The other 190 cases all passed; 83% below the current gate |
| Frontend full gate | 2 Vitest workers | 77.69 s | 1,526 tests passed, then the production build passed |
| Frontend Vitest only | 2 workers | 42.96 s | `maxWorkers: 2` is hard-coded in `frontend/vitest.config.ts` |
| Frontend Vitest experiment | 4 workers | 25.39 s suite / 25.91 s process | Same 1,526 tests passed; 41% below the two-worker suite |

The independent transcript sample found nine successful full `make ci` observations. The normal
cluster was 333.4–432.2 seconds, median 415.2 seconds, with one 1,051.9-second tail. Twenty
successful, non-documentation-only `make ci-changed` observations had a 379.7-second median.

### The dominant critical-path defect

`backend/tests/test_demo_data.py::test_sandbox_reset_bootstrap_cycle_preserves_identity_and_audit`
was 194.77 seconds in the audit run. Across 17 independent transcript observations its median was
203.23 seconds, with a 117.29–837.78-second range. The whole integration suite's transcript median
was 242.3 seconds. One test therefore consumes about 84% of median integration wall time and sets
the critical path regardless of additional xdist workers.

That case performs valuable checks, but it couples lifecycle semantics to production-sized demo
volume. It:

- loads eight runs and 52,667 rows into each of the raw, normalized, and curated measurement
  layers;
- inventories them, exercises dry-run and incorrect-confirmation behavior, and resets them;
- proves workspace, role, user, membership, and audit identity survive;
- deletes eight retained-source directories; and
- loads the eight-run corpus and all measurement layers a second time.

When only this case was removed, all other integration setup, migrations, isolation, and 190 tests
completed in 42.10 seconds with four workers. This is direct evidence that the first optimization
hill is semantic/scale separation, not indiscriminate sharding.

### Hosted evidence

Recent hosted runs currently fail before any steps start, consistent with the repository's
documented Actions spending-limit condition, so they cannot measure the current code. The latest
usable runs predate the removal of coverage from merge gates and the integration xdist change:

- run `32606717101` took 10:26 end to end; its backend job took 10:02, including 1:41 unit tests
  with coverage and 7:32 integration tests with coverage;
- run `32626066135`, a frontend-only push, took 4:22 end to end; its frontend job took 3:59,
  including 1:59 of Vitest and 1:09 of build;
- the current workflow comment records a roughly 11-minute green consolidated backend job.

These runs are useful historical context, not the target baseline. Phase 0 must establish a fresh
hosted baseline when runner execution is available again.

### Model-development opportunity

The requested independent subagent analysis parsed every fermPlot Codex session transcript from
August 27–29: 28 session files and 64 completed turns. It used completed command timestamps,
classified direct verification commands (tests, CI targets, lint, typecheck, builds, migrations,
docs, coverage, and audit), and unioned overlapping intervals within each turn so parallel work was
not double-counted.

Results:

- all 64 completed turns: 13.449 agent-hours, of which 4.738 hours (35.2%) were direct
  verification execution;
- 14 turns that demonstrably produced a successful git commit: 6.362 agent-hours, of which
  3.289 hours (51.7%) were direct verification execution and 3.073 hours remained for all reading,
  implementation, debugging, review, documentation, and commit mechanics;
- 14 integration-suite completions had a 242.3-second median; reducing that lane to 60 seconds
  would have recovered about 42.5 minutes using median arithmetic, or 52.4 minutes when applied to
  the observed individual durations.

The defensible planning statement is: **roughly half of recent code-shipping model wall time is
spent executing verification, with a 40–60% uncertainty range.** This is a recent 2.5-day sample,
not a population estimate. It includes lint/build/docs work, so it is broader than assertion-only
test time; it excludes time diagnosing failures and visual QA, so it does not capture the entire
verification burden. Residual time is not pure code-writing time.

If direct verification time falls by 70–78% and the task mix remains comparable, the sampled
commit-producing workload would recover roughly 2.3–2.6 agent-hours and its end-to-end wall time
would fall about 36–40%. This is an opportunity projection, not a promised productivity result.

## Root causes

### 1. A scale scenario is in the ordinary integration critical path

The 52,667-row reset/bootstrap cycle is a semantic correctness test, a production demo-profile
test, and a scale test at the same time. xdist cannot shorten a single item. Its highly variable
runtime also explains much of the suite's long tail.

### 2. Local orchestration is serial

`make ci` lists backend, compose, frontend, docs, integration, and security prerequisites in order.
Ordinary Make execution runs them serially even though most are independent. The critical path is
therefore the sum of lanes rather than the maximum lane.

### 3. Backend setup mutates one environment repeatedly

The current full ordering installs the test group, removes it for model-docstring validation,
installs docs dependencies, and then removes docs dependencies to restore the test group for
integration. `test-db-check` invokes `uv run` before the explicit integration sync, which can also
install the default development set. The audit directly observed dozens of packages being installed
and uninstalled between adjacent gates. This is fast on a warm cache but prevents safe concurrent
lanes, obscures cold-start cost, and makes behavior depend on the preceding command.

### 4. Conservative worker caps leave measured parallelism unused

Backend unit tests are serial. Integration is fixed at two workers and `--dist=load`. Vitest is
fixed at two workers. Four-worker experiments passed and materially improved every tested suite on
the reference workstation. Hosted runner worker counts still require their own grid because the
available cores and memory differ.

### 5. Frontend analysis is repeated

The frontend gate runs explicit ESLint and `tsc --noEmit`, then Next's production build reports
"Linting and checking validity of types" again. TypeScript incremental state and a 382 MiB Next
cache exist locally, but the contract does not state which analysis invocation is authoritative or
how caches are validated. Expected-error tests also emit very large stderr logs, increasing noise
and hiding unexpected failures.

### 6. Change routing is safe but coarse

Every ordinary backend path selects unit, integration, and dependency audit. Every frontend path
selects lint, typecheck, all Vitest files, and a production build. Security results depend primarily
on dependency inputs, and production builds rarely need to rerun for test-only changes. The current
fail-open behavior is correct; the ownership granularity can improve without weakening it.

### 7. Hosted topology explicitly prefers billed-minute efficiency over latency

The backend workflow deliberately consolidated unit, integration, and security into one sequential
job to avoid repeated checkout/setup and billable-minute rounding. Change detection and the final
aggregation job add two short serial stages to every hosted critical path. That may remain the right
cost choice after the suites are fast; it must be re-evaluated with measured wall time and runner
minutes rather than assumed.

## Testing and CI contract

This section is normative for the implementation. Any change to these rules must update this
document and the relevant repository guidance in the same change.

### Correctness and safety invariants

1. `make ci` MUST remain complete merge evidence and MUST be runnable locally. Optimization may
   change its implementation and duration, not silently reduce its correctness coverage.
2. Unit collection MUST continue to reject PostgreSQL access. Integration execution MUST continue
   to require both explicit test DSNs, validate disposable database names, reject product-database
   collisions, and leave clean database/upload state.
3. The frozen baseline MUST still be replayed through every Alembic revision, structural rows MUST
   survive, and modeled schema drift MUST still fail the gate.
4. Workspace ownership, non-enumerating 404 behavior, permission ladders, database lineage, route
   classification, ingestion durability, and the checked-in acceptance profile MUST not lose
   coverage.
5. A scale test may leave the per-change merge path only when a smaller deterministic test proves
   the same logical contract and the production-sized scenario is assigned to an explicit,
   observable scale lane. Tests are never moved merely because they are slow.
6. Retries MUST NOT turn a flaky test green. A failing or flaky test is fixed, reverted, or assigned
   an owner and a visible blocking issue; it is not silently quarantined.
7. Caches MAY improve speed but MUST be disposable optimizations. A cold run and a cache-disabled
   run MUST produce the same pass/fail result.

### Public feedback tiers

| Tier | Purpose | Completeness | Initial budget |
| --- | --- | --- | ---: |
| `make test-changed BASE_REF=...` | model/developer inner loop | impact-selected, fail-open to the owning full lane | p50 <= 15 s; p95 <= 30 s |
| `make ci-changed BASE_REF=...` | branch iteration | all lanes owned by the diff; unknowns run everything | p50 <= 45 s for single-area changes; p95 <= 90 s |
| `make ci` | required local/hosted merge evidence | all ordinary correctness, static, build, migration, and dependency checks | local warm p50 <= 90 s; p95 <= 120 s |
| `make ci-scale` | production-sized lifecycle and data-volume scenarios | named scale contract, no duplication of ordinary unit cases | target <= 5 min initially, then ratchet |
| `make acceptance` | guarded cross-feature persona and exact cleanup proof | checked-in profile, two passes, fail on skip | explicit pre-release/high-risk evidence |
| `make coverage` | coverage analysis | unit + integration instrumentation | non-merge reporting command |

Hosted initial budgets, once current runners work again, are p50 <= 150 seconds and p95 <= 240
seconds for a full relevant PR gate. Time to the first actionable failure should have p50 <= 20
seconds locally and <= 60 seconds hosted. Budgets begin as reported metrics; they become blocking
only after at least 20 representative green samples establish a stable p95.

Those are milestone budgets, not permission to stop. After the 90- and 60-second milestones, the
budgets ratchet toward a 20–30-second warm local full gate, <= 60-second hosted relevant gate, and
2–5-second affected-test loop. A missed north-star triggers another bottleneck analysis; it does
not automatically redefine the target upward.

### Ease-of-adding-tests contract

1. A new pure test MUST need no central registry: place it under the existing test root and it is
   collected automatically.
2. A test that opens PostgreSQL MUST carry the integration marker and use guarded fixtures. A test
   needing true commit/multi-connection/DDL isolation MUST carry a dedicated isolation marker once
   the transaction-backed fast fixture exists.
3. A scale test MUST declare why volume, rather than semantics, is under test and MUST use a named
   fixture/profile. Ordinary correctness cases SHOULD use the smallest data set that crosses the
   relevant boundary.
4. Real sleeps and wall-clock debounce waits are prohibited unless elapsed time is the behavior
   under test. Use fake clocks, barriers, events, or deterministic polling.
5. Shared builders MUST make workspace ownership, actor, run, and measurement counts explicit.
   Builders may supply safe defaults, but must not hide cross-workspace relationships.
6. Expected warnings/errors MUST be asserted or captured locally. Unexpected console output and
   network requests MUST fail tests rather than flood CI logs.
7. New lane/marker/ownership rules MUST have contract tests, just as `scripts/ci_changed.py` does
   now. An unclassified source path MUST continue to fail open.

### Performance governance

- Every gate emits machine-readable lane, setup, collection, test, and teardown timings.
- The tracked metrics are p50/p95 wall time, time to first failure, runner minutes, peak memory,
  flake rate, cache hit state, collected test count, and deselected/skipped count.
- Optimization decisions use medians from randomized A/B order plus p95 reliability; a single warm
  run is insufficient.
- Maintain a zero-based lower-bound model alongside the observed baseline. At minimum it includes
  total useful CPU work divided by safe concurrency, genuinely serial startup/critical sections,
  storage/database saturation, cache transfer cost, and the longest indivisible test item after
  considering decomposition. Recompute it after every major phase; do not extrapolate the floor
  from current Make targets or test files.
- A change is accepted when it preserves test inventory/contracts, passes soak validation, and
  improves the target metric by at least 10% or removes material complexity. Otherwise it is
  reverted rather than accumulated.
- Budgets ratchet downward after stable wins. They do not automatically rise when the suite grows;
  the owner must explain and approve a budget change.
- "No further optimization is possible" is not an acceptable conclusion. A stopping proposal must
  identify the measured irreducible serial work, show that alternative partitioning/environments/
  caching/execution models were tested or concretely rejected, and quantify the maintenance and
  reliability cost of the next two plausible improvements.

## Hill-climbing implementation plan

### Phase 0 — Make time visible and reproducible

Deliverables:

1. Add a small standard-library timing runner behind Make that records one JSON/NDJSON record per
   lane: command, commit, machine/runner class, cold/warm label, cache state, start/end, exit code,
   selected/collected/skipped counts, and artifact paths.
2. Add `make ci-benchmark RUNS=...` with cold and warm modes. It must never point at a product DB and
   must use the existing test-DB guard.
3. Emit pytest JUnit plus duration data, Vitest JUnit/JSON, Next build duration, and a GitHub Step
   Summary. Upload compact timing artifacts even on failure; do not upload caches or huge logs as
   timing evidence.
4. Check in a performance-budget data file and validate its schema. Start in report-only mode.
5. Capture at least 10 warm and 5 cold local baselines, plus 20 hosted runs when Actions execution
   is restored. Separate docs-only, frontend-only, backend-only, and cross-stack changes.
6. Extract the duplicated inline model-docstring validator into one tested script invoked by both
   Make and Actions.

Exit criteria:

- repeated runs produce comparable machine-readable reports;
- failed and interrupted commands still report and clean guarded resources;
- recorded test counts match 1,535 non-Postgres, 191 Postgres, and 1,526 frontend cases at this
  baseline, subject only to intentional concurrent repository changes;
- no gate is slower by more than 5% simply because instrumentation is enabled.

### Phase 1 — Eliminate the 200-second serialized hotspot

First profile the case by named spans: metric seed, first corpus load, inventory, dry reset, real
reset, filesystem cleanup, and second corpus load. Record SQL statement counts, batch sizes, row
counts, and time in parsing, inserts, quality processing, audit generation, and timestamp rebasing.
Do not optimize from a whole-test profile alone.

Then split the concerns:

1. Create a deterministic mini sandbox fixture with two runs and a small number of samples, while
   preserving multiple metrics, raw/normalized/curated rows, events, phases, mappings, retained
   files, and an anomaly. Use it for the ordinary reset/bootstrap lifecycle test.
2. Keep the actual checked-in eight-run manifest's identity, checksums, expected counts, and recipe
   reproducibility under cheap pure tests (some already exist).
3. Keep one production-sized eight-run lifecycle case under `ci-scale`. It must prove the full
   52,667-row inventory, reset, retained-file cleanup, identity/audit preservation, and repeat load.
4. If profiling shows production ingestion/reset is inefficient, optimize the shipped bulk path
   (bounded `COPY`/executemany batches, set-based operations, reduced flushes, and indexed inventory
   queries) rather than weakening the scale case. Re-run production data-path performance records
   after any such code change.
5. The ordinary lifecycle test should complete in <= 10 seconds on the reference machine. The
   entire four-worker integration gate should remain <= 60 seconds.

Validation:

- compare before/after entity inventories and identity/audit assertions, not just pass status;
- run the mini lifecycle test 30 times and the scale case at least five times;
- interrupt each load/reset phase once and prove the next guarded run recovers cleanly;
- run `make acceptance` because reset and workspace isolation are high-risk surfaces;
- retain a direct link from the mini test to the scale scenario so future contributors see both.

Rollback trigger: any missing lifecycle assertion, changed product behavior not separately reviewed,
or p95 above 15 seconds for the mini case.

### Phase 2 — Turn on measured intra-suite parallelism

1. Add configurable backend-unit workers and use `--dist=worksteal`. Start with four locally; test
   1/2/3/4/6 workers and choose the lowest stable p95 per machine class. Do not use unrestricted
   `-n auto` on shared or memory-constrained runners.
2. Benchmark integration 1/2/3/4 workers after Phase 1. Preserve one working DB and one immutable
   template per worker until a later isolation change proves equivalent.
3. Raise Vitest from two to four workers on capable local machines. Benchmark threads versus forks,
   peak RSS, and 2/3/4/6 workers. Hosted defaults may stay at two if that runner is CPU-bound.
4. Replace real 120/400 ms frontend waits and debounce timers with fake timers where elapsed wall
   time is not the assertion. Audit `waitFor` calls for polling that can be replaced with a direct
   state/event boundary.
5. Capture expected error logging and make unexpected `console.error`, `console.warn`, unhandled
   rejection, and fetch calls fail. This keeps logs small and makes failures actionable.

Measured starting points are 44.44 -> 15.54 seconds for backend unit and 42.96 -> 25.39 seconds for
Vitest. These results authorize a soak experiment, not an unconditional hard-coded worker count.

Exit criteria:

- 30 consecutive green runs per changed suite and 10 full-gate runs;
- zero leaked worker databases, processes, ports, or upload directories after success, failure, and
  cancellation;
- peak memory stays below 75% of the machine/runner limit;
- p95 improves at least 20% over Phase 0.

### Phase 3 — Stabilize setup, then make local CI a DAG

1. Create one explicit backend CI environment containing the union of runtime, test, docs, and lint
   dependencies, or separate lock-keyed environments if measurements show the union is expensive.
   Never let adjacent lanes install/uninstall each other's groups.
2. Put ruff in a pinned lint dependency group and invoke the pinned tool, rather than allowing
   `uvx` network/tool resolution to vary independently of the lock.
3. Make setup an explicit prerequisite: one backend sync, one Bun install, one guarded DB readiness
   check. All subsequent commands use no-sync/frozen behavior.
4. Express lane dependencies in one readable declarative map and run independent lanes with a
   resource-aware scheduler. Keep Make as the public interface. A small Python orchestrator is
   preferable to opaque shell backgrounding because it can cap CPU, stream grouped logs, propagate
   signals, wait for cleanup, and emit timings.
5. Start cheap deterministic checks first (guards, ruff, docstring contract, changed direct tests)
   to minimize time to first failure. Once they pass, run backend unit, Postgres integration,
   frontend tests/static checks, docs, compose validation, and dependency audit concurrently where
   resources permit.
6. Do not run frontend and backend worker counts as if each owned the whole machine. Allocate a
   total CPU/memory budget; for example, four backend and four frontend workers on the 12-core
   reference host, leaving headroom for Next/Postgres, then tune from evidence.

Exit criteria:

- warm local `make ci` p50 <= 120 seconds before frontend/database architecture work;
- cancellation terminates children and restores clean DB/upload state;
- individual lane commands remain runnable for diagnosis;
- grouped logs clearly identify the first failure and all completed lane results.

### Phase 4 — Remove duplicate frontend work and exploit safe caches

1. Establish which invocation owns ESLint and TypeScript correctness. Preferred experiment: make
   explicit lint and typecheck prerequisites authoritative, then run a CI-only production build
   with Next's duplicate lint/type passes disabled. Add a guard test proving that build cannot run
   in this mode unless both authoritative checks completed successfully.
2. Compare that design with the simpler alternative of letting `next build` own lint/type and using
   standalone commands only for fast inner-loop feedback. Choose the smaller contract that catches
   an injected lint and type error in both local and hosted gates.
3. Benchmark TypeScript `.tsbuildinfo`, Bun's download cache, and `.next/cache` independently. Cache
   keys include tool versions, lockfile, config, platform, and relevant environment. Measure cache
   transfer/compression time: the current local Next cache is 382 MiB and may cost more to move than
   it saves.
4. Cache only intermediate compiler data, never final build output as correctness evidence. Always
   run one cache-disabled build in the validation matrix.
5. Evaluate Biome as a fast first-pass linter only after documenting the Next/ESLint rules it does
   not replace. Do not trade away hooks, accessibility, or framework correctness for speed.

Targets: frontend full gate p50 <= 45 seconds locally, cache-disabled <= 60 seconds, with the same
1,526 tests and production route/build output.

### Phase 5 — Make change selection more precise without making it trusted

1. Extend the shared classifier outputs from broad frontend/backend ownership to stable concerns:
   backend unit, backend Postgres, migrations/schema, dependency audit, frontend tests, frontend
   static analysis, frontend production build, docs, and compose.
2. Dependency audit runs on dependency/lock/container-input changes, scheduled mainline evidence,
   and explicit full releases. Ordinary Python source edits reuse the unchanged dependency result
   rather than contacting the network again.
3. Test-only frontend edits skip the production build unless they touch shared config or a source
   module. Documentation-only behavior remains no-lane where safe.
4. Add `make test-changed` using conservative source-to-test impact data. Candidate mechanisms are
   Vitest's related/changed mode and a local-only Python coverage/import map. Unknown, stale, or
   missing impact data runs the complete owning lane.
5. Keep `make ci` exhaustive. Impact selection accelerates the inner loop and branch iteration; it
   is not the final correctness argument.
6. Add mutation-style classifier tests: every tracked repository path is known, representative
   source/test/config changes select the expected lanes, deletions and renames work, and an unknown
   path selects everything.

Exit criteria:

- a replay over recent commits shows no false negatives against the full gate;
- 30 shadow-mode PR comparisons match full-gate outcomes;
- median single-area `ci-changed` is <= 45 seconds;
- the classifier remains smaller and easier to read than the workflow it controls.

### Phase 6 — Reduce Postgres reset cost after the critical path is healthy

Per-case database cloning is safe and understandable, so replace it only with evidence.

1. Instrument clone/reset/template migration separately. Establish how much of the post-Phase-1
   39-second suite is database lifecycle overhead.
2. Introduce a transaction/savepoint-backed fixture for tests whose application sessions can bind
   to one connection. Restart nested savepoints after application `commit()` calls and roll the
   outer transaction back per case.
3. Keep clone isolation for true multi-connection commit visibility, advisory locks, worker
   concurrency, migrations/DDL, process-bound code, and crash/recovery behavior. Enforce the choice
   with a marker and tests for the fixture itself.
4. Evaluate a single session-built immutable template shared by workers only if concurrent clone
   behavior is proven safe; never terminate another worker's legitimate template connection.
5. Compare transaction, template clone, and schema-per-test approaches on speed, fidelity, cleanup,
   and contributor complexity. Prefer the smallest mechanism that preserves production transaction
   semantics.

Target: ordinary Postgres suite p50 <= 25 seconds, p95 <= 40 seconds, without moving additional
correctness cases to the scale lane.

### Phase 7 — Break the one-minute boundary

At this point, re-profile from zero rather than polishing the original topology. Build a critical
path from individual work items and ask what must actually execute, what can execute concurrently,
and what can be proven reusable. The purpose of this phase is to prevent a 45–60-second result from
being mislabeled "optimal" simply because every current lane looks individually reasonable.

1. **Use the cheapest correct test environment.** Frontend tests currently inherit `happy-dom` and
   the global browser setup by default, including pure parsers, schemas, endpoint serializers, and
   numeric helpers. Make Node the default and opt only DOM/component files into `happy-dom` after an
   inventory proves the boundary. Split setup files by environment so pure tests do not initialize
   browser globals, storage, observers, or timers.
2. **Partition by work, not historical files.** Record item-level duration and use
   longest-processing-time bin packing or work stealing for each run. If one file remains the
   scheduling unit and sets
   the critical path, split it by coherent behavior or teach the runner to shard its cases. File
   boundaries are a readability choice, not an execution law.
3. **Amortize startup in the inner loop.** Keep warm Vitest/TypeScript/Python workers and a prepared
   disposable database available to the model/developer loop, invalidated by input hashes. The clean
   merge gate still proves cold-start correctness, but ordinary edit/test cycles should not repay
   interpreter startup, module transform, app import, schema migration, or catalog seed when their
   inputs did not change.
4. **Make the full gate incrementally hermetic.** Evaluate content-addressed results for lanes or
   test shards whose complete inputs can be named: source dependency closure, test code, fixtures,
   lockfiles, toolchain, platform, relevant environment, schema revision, and runner contract. A
   cache hit is acceptable evidence only after deliberate invalidation tests and periodic cold
   revalidation. An incomplete key must fail open and execute.
5. **Overlap compilation and assertions.** Once one dependency install completes, schedule Next
   compilation, frontend tests, backend tests, migration proof, docs, and audit according to CPU/
   memory/I/O needs rather than lane names. Avoid a broad "frontend" lane that serializes unrelated
   Vitest and build work. Reserve enough CPU for the production build while I/O-heavy Postgres cases
   proceed.
6. **Attack import/collection/transform overhead.** Profile Python collection and repeated app
   imports per xdist worker, and Vitest transform/collection by environment. Consider pre-fork or
   persistent workers, smaller plugin/setup surfaces, test module dependency cleanup, and generated
   test manifests only when they remain automatic and fail-open.
7. **Remove duplicate end-to-end paths.** Map every expensive assertion to the exact contract it
   proves. When two integration/acceptance/build paths prove the same thing, retain the smaller or
   more production-faithful one and add a contract test that prevents the overlap from returning.
   This is evidence-based deduplication, not coverage reduction.
8. **Use distributed execution if local resource saturation becomes the real floor.** Deterministic
   shards may run on isolated local or remote workers and stream one aggregate result. Include queue,
   transfer, provisioning, cleanup, and runner cost in wall time. Distribution is valuable only when
   it reduces end-to-end latency, not when it moves waiting out of one log.
9. **Continuously split the critical item.** After every experiment, sort the complete gate by
   critical-path contribution and optimize the largest item again. A 10-second build, 8-second DB
   case, or 6-second test file is a new candidate, not an excuse to average it into a fast suite.

Phase target: warm local full p50 <= 30 seconds, p95 <= 45 seconds; affected-test p50 <= 5 seconds,
with a 2-second stretch target. A cache-disabled clean full gate should remain <= 60 seconds. If
these targets are missed, publish the lower-bound model and the next experiments rather than
declaring the current result a floor.

Exit criteria:

- environment classification catches an injected DOM dependency in a Node test and vice versa;
- cache invalidation tests cover source, transitive dependency, fixture, lockfile, toolchain,
  environment, and schema changes, plus deliberate cache corruption;
- item-level scheduling remains automatic when tests are added, renamed, parametrized, or deleted;
- 30 warm-loop runs and 10 cache-disabled full gates pass without retry or leaked state;
- the measured critical path, aggregate CPU, memory, I/O, and cache transfer data explain at least
  90% of observed wall time.

### Phase 8 — Retune hosted CI for elapsed time and cost

Only after local lanes meet their budgets:

1. Restore fresh hosted baselines and measure runner queue, image/service startup, checkout,
   dependency setup, test execution, artifact upload, and aggregation separately.
2. A/B the consolidated backend job against parallel unit/integration/security jobs. Split only if
   it cuts relevant PR wall time by at least 20% and the measured runner-minute increase is within
   the project's explicit monthly budget.
3. Evaluate starting diff-owned jobs immediately versus the current detect-changes dependency.
   Preserve one required aggregate status and fail-open routing. Do not multiply always-started jobs
   merely to save ten seconds while the spending cap is binding.
4. Prebuild a pinned CI toolchain image containing stable system tools such as Graphviz only if
   apt/setup remains material after caching. Rebuild it from reviewed lock/tool inputs and pin by
   digest.
5. Evaluate larger or ephemeral self-hosted runners last. Include current provider pricing,
   security isolation, patching, secret exposure, queue time, and maintenance in the experiment;
   faster hardware is not a substitute for fixing a serialized 200-second test.
6. Keep draft-PR deferral and cancellation of superseded PR runs. Preserve non-cancellation of
   distinct main pushes.

Hosted target: relevant PR evidence p50 <= 150 seconds and p95 <= 240 seconds, with runner-minute
cost reported beside wall time.

After the code/test architecture phases are stable, the hosted stretch target becomes p50 <= 60
seconds and p95 <= 90 seconds for a relevant warm-cache PR. Queue time is reported separately and
remains an optimization target rather than being hidden from developer-perceived latency.

### Phase 9 — Ratchet and prevent regression

1. After 20 stable samples, make p95 budgets blocking with a small consecutive-breach rule rather
   than failing on one noisy run.
2. Post a concise timing delta for each PR: current versus main p50/p95, slowest tests/files, cache
   state, test-count changes, and runner minutes. Do not post repeated issue comments; use the check
   summary/artifact.
3. Fail when a new test exceeds the scale threshold without a scale marker/rationale, when real
   sleeps are introduced, or when an unclassified path appears.
4. Review the top ten test and setup costs monthly. Optimize the new critical path and lower budgets
   after durable wins. If a stopping point is proposed, apply the anti-premature-ceiling evidence
   rule instead of relying on a general claim of diminishing returns.

## Validation protocol for every phase

### A/B timing method

1. Pin the same commit, machine/runner class, worker count, database image, and dependency locks.
2. Record cold and warm cache states separately. Never compare a cold baseline to a warm candidate.
3. Randomize baseline/candidate order to reduce thermal, background-load, and cache-order bias.
4. Use at least 10 repetitions for sub-two-minute lanes, five for longer gates, and 20 hosted
   samples before enforcing budgets.
5. Report median, p95, range, CPU time, peak RSS, and test counts. Preserve raw timing artifacts.
6. Accept a speed change only when the median improves >= 10%, p95 does not materially regress,
   and the correctness/reliability checks below pass.
7. Report the gap between observed wall time and the zero-based lower-bound model. When the gap
   shrinks, refine the model by decomposing the new critical item; do not substitute the current
   slowest item for the lower bound.

### Correctness parity

- Compare collected node IDs and explicit deselections/skips before and after.
- Inject one representative failure into each lane and prove the public target fails with an
  actionable lane/test name.
- Run cache-disabled and clean-environment variants.
- For database changes, compare table/sequence baselines, workspace ownership, structural rows,
  migration head, filesystem cleanup, and worker-database cleanup.
- Run `make ci`, `make acceptance`, and `make coverage` after fixture/isolation architecture changes.
- Compare coverage reports as diagnostic evidence; coverage percentage alone does not establish
  semantic parity.

### Reliability and cleanup

- Thirty consecutive changed-suite runs and ten complete gates must pass without retry.
- Exercise SIGINT/cancellation during setup, test, build, and teardown.
- Prove no surviving child processes, ports, test DBs/templates, temporary uploads, or corrupted
  caches.
- Run with shuffled test order periodically to expose hidden ordering dependencies.
- Verify the database connection budget and peak memory under maximum chosen parallelism.

### Contributor usability

- Have a fresh worktree run each public target using only documented prerequisites.
- Add one representative unit, integration, scale, and frontend test and verify where each is
  collected without editing unrelated lists.
- Confirm individual lane reruns and last-failed workflows are obvious from failure output.
- Keep `make help`, `AGENTS.md`, and `docs/verification-commands.md` synchronized with delivered
  commands and their actual semantics.

## Milestone scoreboard

| Milestone | Expected local p50 | Evidence required before continuing |
| --- | ---: | --- |
| Baseline instrumentation | ~415 s full | repeatable warm/cold lane reports, no >5% observer cost |
| Scale hotspot separated/optimized | ~220 s serial full; <= 60 s integration | semantic parity, scale lane, 30/5-run soak |
| Intra-suite parallelism | ~170–190 s serial full | backend unit <= 20 s, Vitest <= 30 s, zero leaks/flakes |
| Parallel local DAG + stable setup | <= 120 s full | cancellation/cleanup proof, readable grouped logs |
| Frontend deduplication/cache wins | <= 90 s full | injected lint/type/build failures, cold-cache parity |
| Database reset fast path | stretch 60–75 s full | transaction/clone fidelity matrix, p95 <= 40 s integration |
| Zero-based execution architecture | <= 30 s warm full; <= 60 s clean full | environment split, item scheduling, invalidation proof, lower-bound model |
| Hosted topology retuned | <= 150 s initial, <= 60 s stretch p50 | 20-run shadow/A-B evidence plus runner-minute budget |

The scoreboard is intentionally ordered. If an earlier phase misses its exit criteria, do not hide
the miss with unmeasured runners, sharding, caching, or selective execution. Measured versions of
all four remain valid later experiments; they are not substitutes for understanding the critical
path.

## First implementation slice

The first PR should be deliberately narrow and high leverage:

1. Add timing artifacts and a report-only budget file.
2. Add markers/targets for ordinary integration versus production-sized scale integration.
3. Replace the ordinary sandbox lifecycle test's data with the deterministic mini sandbox while
   keeping all lifecycle/identity/audit/filesystem assertions.
4. Keep the current eight-run/52,667-row scenario intact under `make ci-scale`.
5. Run the complete Phase 1 validation protocol and publish before/after timings.

Do not combine the first PR with Make DAG orchestration, frontend changes, hosted job splitting, or
transaction-backed database fixtures. A single-cause 243 -> <= 60-second integration improvement
is easier to review, verify, and revert, and it unlocks reliable measurement of the next critical
path.

## Reproduction notes for the opportunity estimate

The session-level estimate can be reproduced from local Codex JSONL transcripts by:

- selecting files whose `session_meta.payload.cwd` contains `fermplot-redesign`;
- reading `task_complete` turn IDs and `duration_ms` for completed-turn wall time;
- selecting completed command records in the same turn/repository whose commands invoke the
  canonical verification categories;
- unioning command start/end intervals within each turn; and
- defining a commit-producing turn only when a successful `git commit` command completed.

This analysis reads local session metadata and command timing only. It must not be added to normal
CI, committed as raw transcripts, or used to expose prompts, secrets, environment values, or other
session content. Future opportunity estimates should report only aggregate durations and method.


## Implementation status (2026-08-30)

Measured on the 12-core reference host (Docker Desktop VM: 2 CPUs, 3.8 GiB) at the tip of
`feature/testing-ci-speed`, warm caches, same test inventory as the baseline plus the new
contract tests. Raw records: `.ci-timings/lanes.ndjson` (`make ci-timing-report`).

| Gate / lane | Baseline | Now | Notes |
| --- | ---: | ---: | --- |
| `make ci` warm full gate | 415 s median (serial) | **46–48 s** (3 runs: 46.2, 46.9*, 48.5) | parallel lane graph; critical path = integration under host contention |
| `make ci-integration` alone | 243 s | **35.7 s** (6 workers) | 4: 49 s, 6: 45 s, 8: 44 s before COPY/fsync; DB VM saturated at 160–195 % of 2 CPUs |
| `make ci-backend-unit` alone | 47 s | 15–18 s | 4 worksteal workers |
| Vitest alone | 43 s | 21.4 s | 4 workers; node default + happy-dom for `.tsx` |
| `make ci-frontend` | 78 s | ≈ 32 s critical (static 7 s → build 17 s; test 30 s alongside) | build skips Next's duplicate lint/type pass under the gate |
| `make ci-scale` | (was inside integration: 195–838 s per run) | 100 s | eight-run sandbox: load 163 s → 33.5 s after revision 0005 + COPY |
| `make test-changed` | — | 1.6 s (one backend file), 9.4 s (widely imported frontend module) | |

\* the 46.9 s figure is the run whose per-lane breakdown appears in the first PR commit.

What was done, by phase:

- **Phase 0**: `scripts/ci_timing.py` (NDJSON per lane, `report`), `make ci-benchmark`,
  `ci-budgets.json` (report-only) with a schema test, the model-docstring validator extracted
  into `backend/scripts/validate_model_docstrings.py` (tested; used by Make and the workflow).
- **Phase 1**: profiled by span. The 200 s case was not xdist-bound but *planner*-bound: the
  curated-lineage constraint trigger's JOIN was planned as a rescan of
  `measurements_normalized` whenever that table had no statistics (every fresh clone), making
  bulk inserts quadratic (767 rows/s) and the `ts_utc` restamp re-fire it per row. Revision
  `0005_planner_proof_lineage_triggers` (two PK lookups; triggers fire on `UPDATE OF` lineage
  columns only) took the eight-run load 163 s → 44 s with unchanged enforcement — this also
  explains the 117–838 s spread in the transcripts. The lifecycle test now runs on a two-run
  corpus built by the same manifest adapter (7.5 s) and shares one assertion helper with the
  scale-marked eight-run case under `make ci-scale`.
- **Phase 2**: unit 4 workers worksteal; integration 6; Vitest 4 (`CI_*_WORKERS`; hosted 2).
- **Phase 3**: `scripts/ci_gate.py` lane graph (one union `uv sync` + one `bun install`,
  `CI_ENV_READY=1` stops per-lane re-syncs, cheap checks first, CPU budget, grouped logs,
  signal forwarding, per-lane timing); ruff from a locked `lint` group; `make ci-serial`.
- **Phase 4**: static lane authoritative; `CI_STATIC_CHECKED=1` (gate-only) disables Next's
  duplicate ESLint/TypeScript pass; contract test pins build ← static.
- **Phase 5**: `make test-changed` with static import graphs for both ecosystems
  (`vitest related` did not follow even a direct relative import here); unclassifiable
  inputs run the owning lane; contract tests including a real-graph check.
- **Phase 6 (first steps)**: `app.db.bulk` streams `COPY` (44 → 33.5 s for the eight-run
  load; integration 41 → 36 s); disposable databases run with `fsync`, `synchronous_commit`
  and `full_page_writes` off (dev compose override + a workflow step; production compose
  untouched), −11 % on the lane because each of the 191 per-case `DROP DATABASE`s forces a
  checkpoint. The redundant up-front migrate left the lane.
- **Phase 7 (first step)**: Vitest projects — node by default, happy-dom for `.test.tsx` and
  17 opted-in `.test.ts` files; environment phase 14.5 → 9.9 s.

Rejected with evidence: Vitest `pool: 'threads'` (−10 % but one test fails under it);
`CREATE DATABASE … STRATEGY FILE_COPY` (no difference: ~20 ms either way serially);
app-side `ANALYZE` after bulk loads (works locally, but the production app role has no
`ANALYZE` privilege, so the schema-side fix was chosen).

### Lower-bound model (recomputed)

- **Integration lane**: 214 item-seconds at 6 workers (call 135 s, per-case clone setup 78 s).
  DB time per run 112 s: measurement-layer inserts 59 s, per-row lineage trigger lookups
  21.6 s (1.6 M nested statements), create/drop database 21.5 s. The compose database runs on
  a 2-CPU Docker Desktop VM and sits at 160–195 % for the whole lane, so more pytest workers
  only queue. Floor on this VM ≈ DB CPU / 2 ≈ 35 s — which is where the lane is.
- **Full gate**: ≈ 450 CPU-seconds of lane work / 12 cores ≈ 37 s if perfectly packed; the
  46–48 s observed is that plus the DB VM ceiling and scheduling slack.

### Next experiments, in order of expected payoff

1. **Give the DB VM more CPUs** (Docker Desktop → Resources; a human setting). Everything
   integration-side is bounded by those two vCPUs; 4–6 should put the lane near 25 s and the
   gate near 40 s with no code change. Re-run the worker grid afterwards.
2. **Statement-level lineage triggers with transition tables** (one set-based join per
   INSERT instead of 1.6 M nested lookups per run). Changes `DEFERRABLE` semantics that no
   code uses (`SET CONSTRAINTS` appears nowhere) but the contract docs describe; needs a
   contract amendment before it is done.
3. **Transaction-backed fixture** for cases that can bind to one connection (78 s of clone
   setup per run); keep clone isolation for multi-connection, DDL and worker tests.
4. **Vitest collect overhead** (19 s of module import per run): smaller setup surface, split
   the two largest files (`compare-view` 4.7 s, `search-modal` 3.1 s), fake timers for the
   two 400 ms debounce waits in `use-runs-filters`.
5. **Unit lane CPU** (60 CPU-s for 1,546 cases): app import per worker and `TestClient`
   construction dominate; profile collection.
6. Hosted: restore a baseline once Actions minutes exist, then A/B the consolidated backend
   job (Phase 8).
