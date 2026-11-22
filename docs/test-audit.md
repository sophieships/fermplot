# Test-suite audit

How to find production code that no test runs, and functions that tests run but do not
check. The tools are in `backend/scripts/test_audit/` and
`frontend/stryker.audit.config.mjs`. They produce leads, never deletions. Results of a
run go in its GitHub issue, not in this file.

The backend audit has three steps. Each step reads the output of the step before it.

1. Record which lines each test runs.
2. Build the report: the tests that ran each line, and the functions no test ran.
3. Replace each covered function's body with a trivial one, and list the functions whose
   covering tests all still pass.

A full backend run takes most of a night on the reference laptop. Run it from a
separate worktree on a fixed commit, because steps 2 and 3 read the source that step 1
recorded.

## 1. Per-test coverage

From `backend/` in the audit worktree, with the database up. Unit and integration tests
write to one coverage file:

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

Before the coverage runs and every integration pseudo-test run, export
`SCIENTIFIC_REGRESSION_INVOCATION` (any new UUID) and create its directory with
`UV_NO_SYNC=1 uv run python -m tests.scientific_regression.report prepare`, or the
scientific regression tests fail and drop out of the report. Concurrent runs can share
one prepared invocation. A test that fails in any run is left out.

## 2. Report

From `backend/`:

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit report \
  --coverage /abs/out/.coverage \
  --junit /abs/out/unit-junit.xml --junit /abs/out/integration-junit.xml \
  --source-root /abs/audit-worktree/backend \
  --out /abs/out/report
```

Outputs:

- `line-tests.json`: for each source line, the passing tests whose run phase executed
  it. Step 3 plans from it.
- `report.json` and `report.md`: the dropped tests, and the functions under `app/` and
  `scripts/` that no test executed. Stubs (`pass`, `...`, `raise NotImplementedError`,
  `@overload`, `@abstractmethod`) are left out.

Coverage cannot see a subprocess, so code that only the Alembic migration tests, the
fault injection suite or CLI tests run shows as never executed.

## 3. Pseudo-tested functions

The runner swaps a function's new body into the live function while a copy of each
planned test runs, and writes one row per (variant, test) to `results.jsonl`: `killed`,
`survived`, `timeout` (counts as a kill) or `error` (counts as neither). Each test also
gets a `baseline` row from an unchanged run; a test whose baseline fails is dropped.

The variants follow the return annotation: `pass` for a function that returns nothing,
`return True` and `return False` for `bool`, `return None` and an empty value
(`[]`, `{}`, `''`, `0`) otherwise, and an empty generator for a generator.

Plan round one, from `backend/` in the audit worktree. Each function runs against its
first N covering tests, fastest first:

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation plan pseudo \
  --line-tests /abs/out/report/line-tests.json --paths app scripts --root . \
  --first 3 --out /abs/out/pseudo/plan.json
```

The plan prints its cost in test-seconds and writes `plan.args`, the node ids to run.
`--shards N` splits a plan.

Run with the plugin; the integration form is the same inside
`app.db.test_database run --reset --` with the four database URLs set:

```bash
TEST_AUDIT_PLAN=/abs/out/pseudo/plan.json TEST_AUDIT_RESULTS=/abs/out/pseudo/results.jsonl \
  UV_NO_SYNC=1 uv run python -m pytest -n 4 -p scripts.test_audit.mutation.plugin \
  -p no:cacheprovider -q $(cat /abs/out/pseudo/plan.args) -m "not integration and not performance"
```

Run unit and integration tests as two pytest calls with different `TEST_AUDIT_RESULTS`,
and use `uv run python -m pytest` so `scripts` imports.

Plan round two from round one's results. A function whose every variant survived gets
its remaining covering tests, at most `--cap` (default 200):

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation plan pseudo \
  --line-tests /abs/out/report/line-tests.json --paths app scripts --root . \
  --survivors /abs/out/pseudo/results.jsonl --out /abs/out/pseudo2/plan.json
```

Run it the same way, then analyze both rounds together:

```bash
UV_NO_SYNC=1 uv run python -m scripts.test_audit.mutation analyze pseudo \
  --mutants /abs/out/pseudo/mutants.jsonl /abs/out/pseudo2/mutants.jsonl \
  --results /abs/out/pseudo/results.jsonl /abs/out/pseudo2/results.jsonl \
  --out /abs/out/pseudo/report.json
```

The report lists `pseudo_tested` functions (no variant killed), `partially_tested`
functions (some variants survived) and `not_applied` functions (no variant ran to a
result), with the tests that ran each one. It also writes `report.md` beside the JSON.

## Frontend: Stryker on chosen files

From `frontend/`, on the files to check:

```bash
STRYKER_JSON_OUT=/abs/out/stryker/mutation.json STRYKER_CONCURRENCY=4 \
  bunx stryker run stryker.audit.config.mjs --mutate 'src/lib/a.ts,src/lib/b.ts'
```

Stryker writes `mutation.json` and a browsable `mutation.html` beside it, and prints
nothing between the initial test run and the end. The surviving mutants are the lines no
test checks. Most surviving string, array, object and boolean literal mutants change class
names and copy; list the `BlockStatement`, condition, logical, equality, arithmetic and
regex survivors first.

## Rules

- A test is deleted only after a break check. Make the smallest production change that
  breaks what the test asserts, confirm the test fails, and run the tests that stay. If
  none of them fails, keep the test. Coverage and mutation results alone never justify a
  deletion.
- The swapper changes a function's code while each test runs. A function that does its
  work at import, at app build or once per process before the test starts (route
  decorators, OpenAPI declarations, module constants) cannot be checked this way. Check
  such a function by editing the source and running its tests in a fresh process.

The swap also misses a check when the code runs in a subprocess, when the value comes
from a module memo dict or a `cached_property` filled before the variant went live
(`functools` cache wrappers reachable from the module are cleared on every swap), or
when the assertion is in a fixture finalizer or a wider-scope fixture, which runs on the
original code.
