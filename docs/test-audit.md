# Test-suite audit

How to find tests that add nothing, functions that tests run but do not check, and
production code that nothing uses. The tools are in `backend/scripts/test_audit/` and
`frontend/scripts/test-audit/`. They produce candidates and evidence, never deletions.
Results of a run go in its GitHub issue, not in this file.

The audit has four steps. Each step reads the output of the step before it.

1. Record which branches each test runs.
2. Build the report: a cheapest set of tests that keeps all coverage, clusters of tests
   with near-identical coverage, and static signals.
3. Mutate the code that removal candidates reach, and keep the candidates that are the
   only killers of some mutant.
4. Review what is left, then delete it in small pull requests by area.

A full backend run takes most of a night on the reference laptop. Run it from a
separate worktree on a fixed commit, because steps 2 and 3 read the source that step 1
recorded.

## 1. Per-test coverage

Backend, from `backend/` in the audit worktree, with the database up. Unit and
integration tests write to one coverage file:

```bash
export COVERAGE_FILE=/abs/out/.coverage
COV=(--cov=app --cov=scripts --cov-branch --cov-context=test --cov-report= -p no:cacheprovider)
env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 \
  uv run pytest -n 6 "${COV[@]}" --junitxml=/abs/out/unit-junit.xml \
  tests -m "not integration and not performance and not conformance_sweep and not scale"
TEST_DATABASE_URL=... TEST_MIGRATION_DATABASE_URL=... DATABASE_URL=... MIGRATION_DATABASE_URL=... \
  UV_NO_SYNC=1 uv run python -m app.db.test_database run --reset -- \
  uv run pytest -n 6 "${COV[@]}" --cov-append --junitxml=/abs/out/integration-junit.xml \
  tests -m "integration and not scale and not conformance_sweep"
```

Before the coverage runs and every integration mutation run, export
`SCIENTIFIC_REGRESSION_INVOCATION` (any new UUID) and create its directory with
`UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare`, or the
scientific regression tests fail and drop out of the report. Concurrent runs can share
one prepared invocation. A test that fails in any run is left out of the matrix.

Frontend, from `frontend/`:

```bash
TEST_AUDIT_OUT=/abs/out/frontend-coverage bun run vitest run --config vitest.audit.config.ts
```

This writes one JSONL row per test with the statement, branch and function ids it ran.
Code that runs at import time or in `beforeAll` is credited to no test.

## 2. Report

From `backend/` (pass `--frontend` once per JSONL file):

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit report \
  --coverage /abs/out/.coverage \
  --junit /abs/out/unit-junit.xml --junit /abs/out/integration-junit.xml \
  --core-tests /abs/out/protected-tests.txt \
  --frontend /abs/out/frontend-coverage/tests-1.jsonl \
  --source-root /abs/audit-worktree/backend \
  --out /abs/out/report
```

`--core-tests` lists test ids that are never removal candidates. Start from
`uv run pytest --collect-only -q -m core`, and add every test in a file that runs
production code in a subprocess (Alembic in `tests/migration_fixtures.py`, the fault
injection suite, CLI tests). Coverage cannot see a subprocess, so those tests look
identical and empty. The report also protects the scientific regression, analysis
scoring and contract conformance tests, tests with no coverage, and frontend tests that
share an id.

Outputs:

- `report.md` and `report.json`: the cover, the clusters and the signals.
- `candidates.json`: `remove` and `keep` test ids. `remove` is every test outside the
  cover that is not protected.
- `line-tests.json`: for each source line, the tests that ran it. Step 3 plans from it.

Signals are leads, not findings. Known false positives: ESLint `RuleTester` cases have
no `expect`, and does-not-raise tests have no `assert`.

## 3. Mutation

The runner swaps a mutated function body into the live function while a copy of each
planned test runs, and writes one row per (mutant, test) to `results.jsonl`: `killed`,
`survived`, `timeout` (counts as a kill) or `error` (counts as neither). Each test also
gets a `baseline` row from an unmutated run; a test whose baseline fails is dropped.

Plan, from `backend/` in the audit worktree:

```bash
# Functions no test checks: whole-body replacements, the first N covering tests each.
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation plan pseudo \
  --line-tests /abs/out/report/line-tests.json --paths app scripts --root . \
  --first 3 --out /abs/out/pseudo/plan.json

# Removal candidates: operator mutants on each candidate's K rarest lines, run by the
# candidates and by a sample of kept tests on the same lines.
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation plan ablation \
  --line-tests /abs/out/report/line-tests.json --candidates /abs/out/report/candidates.json \
  --paths app scripts --root . --keep-sample 3 --lines-per-test 3 \
  --out /abs/out/ablation/plan.json
```

Each plan prints its cost in test-seconds and writes `plan.args`, the node ids to run.
`--shards N` splits a plan.

Round one samples a few tests per function or line. Plan a second round with
`--survivors <round-one results.jsonl ...> --cap N`: a function whose every variant
survived gets its remaining covering tests, and a mutant that only removal candidates
killed gets the remaining kept tests that run its line. Analyze all rounds together.

Run with the plugin; the integration form is the same inside
`app.db.test_database run --reset --` with the four database URLs set:

```bash
TEST_AUDIT_PLAN=/abs/out/ablation/plan.json TEST_AUDIT_RESULTS=/abs/out/ablation/results.jsonl \
  UV_NO_SYNC=1 uv run python -m pytest -n 4 -p scripts.test_audit.mutation.plugin \
  -p no:cacheprovider -q $(cat /abs/out/ablation/plan.args) -m "not integration and not performance"
```

Analyze:

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation analyze ablation \
  --mutants /abs/out/ablation/mutants.jsonl --results /abs/out/ablation/results.jsonl \
  --candidates /abs/out/report/candidates.json --line-tests /abs/out/report/line-tests.json \
  --plan /abs/out/ablation/plan.json --out /abs/out/ablation/report.json --markdown /abs/out/ablation/report.md
```

`--plan` is required: pass every plan file of every round. Each candidate then lands in
exactly one list: `add_back` (the only killer of some mutant), `removable`, or
`unverified` with the reason. A candidate is `removable` only when each mutant planned
for it was killed by a test that stays or was run with the candidate to a result, so a
large plan can run in two rounds: the kept tests first, then the candidates on only the
mutants the kept tests left alive. Pass both rounds' results with the first round's
full plan. `analyze pseudo` takes the same `--mutants` and `--results` and lists
functions whose whole-body replacements no covering test kills.

Frontend mutation uses Stryker, from `frontend/`, on the files the candidates reach:

```bash
STRYKER_JSON_OUT=/abs/out/stryker/mutation.json STRYKER_CONCURRENCY=4 \
  bunx stryker run stryker.audit.config.mjs --mutate 'src/lib/a.ts,src/lib/b.ts'
cd ../backend && UV_NO_SYNC=1 uv run python -m scripts.test_audit.stryker_results \
  /abs/out/stryker/mutation.json /abs/out/stryker --tests-dir /abs/out/frontend-coverage
```

The converter writes the same `mutants.jsonl` and `results.jsonl`, so `analyze` reads
them too. The audit config has only the JSON reporter, so Stryker prints nothing between
the initial test run and the end.

## 4. Review and delete

Only `removable` is evidence for a deletion. Never delete a test from `unverified`.
Read each candidate before deleting it, and keep it when:

- it is a parametrized case: cases with the same coverage usually check different table
  rows, which function-level mutants do not see;
- it pins a regression, a spec case or a contract example, whatever the mutants say;
- its name says it checks something the mutants cannot reach: a refusal message, an
  order, a timestamp, a permission.

Delete in pull requests of one area each, and run the area's test files with
`make test-integration` or `make test-unit` before pushing.

Then check each deletion by breaking it: make the smallest change to production code
that breaks what the deleted test asserts, confirm the test fails on main, and run the
tests that stay. Put the test back when none of them fails. Reading alone passes
deletions whose named cover checks a different message, field, route or order, and the
audit's operator mutants never change those.

Known limits. A kill is hidden, so a test can look redundant when it is not, when:

- the code runs in a subprocess;
- the value comes from a module memo dict or a `cached_property` filled before the
  mutant went live (`functools` cache wrappers reachable from the module are cleared on
  every swap);
- the assertion is in a fixture finalizer, or in a wider-scope fixture, which runs on
  the original code.

Run unit and integration tests as two pytest calls with different `TEST_AUDIT_RESULTS`,
and use `uv run python -m pytest` so `scripts` imports.
