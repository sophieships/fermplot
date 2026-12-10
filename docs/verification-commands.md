# Verification commands

Every command below exists and runs from the listed directory. `make help` at the repo
root prints the same target list with one-line descriptions.

## Local

| Area | Directory | Command | Checks |
| --- | --- | --- | --- |
| Full local gate | root | `make ci` | Standard CI lanes scheduled as a dependency graph by `scripts/ci_gate.py` (`python3 scripts/ci_gate.py --list ci` prints lanes, CPU weights, dependencies) |
| Full gate, serial | root | `make ci-serial` | The same lanes one after another |
| No services | root | `make ci-fast` | The lanes that need neither the database nor the network |
| Pull-request gate | root | `make ci-pr BASE_REF=origin/main` | Static checks, backend core and selected tests up to 30 backend and 25 frontend test files; backend fallback runs the full unit suite and bounded integration, frontend fallback the full frontend unit suite; gate-definition changes add the gate's own test files; migrations run their full lanes |
| Diff-owned full lanes | root | `make ci-changed BASE_REF=origin/main` | Full lanes selected by the diff; unknown paths or an empty diff run everything, a diff no lane reads runs nothing |
| Inner loop | root | `make test-changed BASE_REF=origin/main` | The pull-request gate's bounded selection, caps and fallbacks for the diff, including uncommitted work (`scripts/test_changed.py`). Migration diffs also use the bounded plan. Not merge evidence |
| Changed API operations | root | `make check-changed-api BASE_REF=origin/main` | Build Schemathesis cases for changed golden OpenAPI operations. Sends no requests |
| Backend | root | `make ci-backend` | Unit tests, ruff, model-docstring validation |
| Backend unit | `backend` | `uv run pytest -m "not integration and not performance and not synth"` | Tests that need no PostgreSQL |
| Synthetic data | root | `make test-synth` | The synthetic-data generator tests (`synth` marker); not part of `ci`, run by every full CI run with a backend change and by pull requests that change the generator or analysis scoring |
| Analysis scoring | root | `make analysis-scoring CORPUS=DIR` | The analysis code against generator truth and physical bounds on a corpus directory, one row per quantity and organism model; non-zero on a tolerance breach ([analysis scoring](analysis-scoring.md)) |
| Backend lint | `backend` | `uv run ruff check .` | Lint and docstring rules from `pyproject.toml` |
| Backend format | root | `make format-backend` | Sorts imports and runs `ruff format`; `make ci-backend-docstyle` and CI check it |
| Focused integration | root | `make test-integration TEST_PATHS=tests/test_runs_api.py` | Selected PostgreSQL tests; skips the scientific-profile verification and the `conformance_sweep` tests |
| Contract conformance | root | `make test-contract-conformance` | The golden-OpenAPI lanes including the generative `conformance_sweep` tests, which no other lane runs; `CONTRACT_EXAMPLES` (default 25) sets examples per pass, `CONFORMANCE_PATHS` selects lane files. Run nightly with 100 examples by `.github/workflows/contract-conformance.yml` |
| Integration | root | `make ci-integration` | Creates the test database if absent, migrates one template per pytest worker, clones a database per case; includes the complete scientific regression profile, excludes `scale` |
| Scientific regression | root | `make ci-scientific` | Independent scalar/specification/unit goldens plus the complete fixed corpus profile and required report inventory; see [scientific regression](scientific-regression.md) |
| Scientific candidate verification | root | `make ci-scientific-candidate-verify` | Verify the exact candidate inventory/content for an explicit invocation without database work; environment setup in [scientific regression](scientific-regression.md) |
| Scientific versions | root | `make ci-scientific-versions BASE_REF=origin/main` | Fails when a response an existing baseline records changed and neither `EVALUATOR_VERSION` nor `RESOLVER_VERSION` moved; needs no services |
| Scientific case debugging | root | `make ci-scientific-case SCIENTIFIC_PYTEST_ARGS='-k CASE_KEY'` | Selected profile cases plus independent goldens; skips complete-profile verification and is not merge evidence |
| Scale | root | `make ci-scale` | `@pytest.mark.scale` cases (production-sized data); not part of `ci`, run by every full CI run with a backend change |
| Runtime budgets | root | `make ci-performance` | Serial `performance` cases on an idle machine; run before releases and after simulator performance changes |
| Fault injection | root | `make ci-fault-injection` | The process-level ingestion fault suite, serially (also inside `ci-integration`) |
| Coverage | root | `make coverage` | Unit + integration with coverage; HTML in `backend/htmlcov/` |
| Module coverage | `backend` | `env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL UV_NO_SYNC=1 uv run pytest --cov=app.<dotted.module> --cov-report=term-missing tests/<test_file>.py` | Unit-test coverage of one module, for checking that a test change lost no lines; lines only integration tests reach need `make coverage` |
| Test-suite audit | `backend`, `frontend` | [test-suite audit](test-audit.md) | Per-test coverage, functions no test runs, pseudo-tested functions and Stryker on chosen frontend files; produces leads, never deletions |
| Security | root | `make ci-security` | `pip-audit` on backend dependencies (needs the network) |
| Frontend | root | `make ci-frontend` | Static lane, Vitest, production build |
| Frontend static | root | `make ci-frontend-static` | ESLint, `tsc --noEmit` |
| Frontend tests | `frontend` | `bun run test:run` | Vitest once |
| Frontend build | `frontend` | `bun run build` | The production build into `frontend/dist/`, as CI and the image build run it |
| Browser journey | root | `make ci-browser-journey` | Headless Chromium against the JWT production build, live API and checkout-owned disposable Compose database. Playwright starts and stops both servers. Failed CI retries retain traces |
| Biome | `frontend` | `bun run check` | Formatting and import order; `make format-frontend` fixes both. Biome's linter is off; ESLint lints |
| Docs | root | `make ci-docs` | ER diagram and Sphinx HTML; part of `make ci`, never of `make ci-changed` or `make ci-pr`; hosted CI builds it on main only |
| Compose | root | `make ci-compose` | Production API/worker service definitions and DB budget |
| Conflict markers | root | `make ci-conflict-markers` | No tracked file holds a merge-conflict marker line, the diff3 base line included; every pull request and main run checks it |
| Acceptance | root | `make acceptance` | Guarded workspace/persona profile, run twice, with baseline restoration checks; needs Bun and both test DSNs (`workspace-demo-runbook.md`) |
| Test DSNs | root | `make test-db-check`, `test-db-create`, `test-db-reset`, `test-db-migrate` | Validate, create, recreate, migrate the disposable test database |
| Dev database | root | `make dev-db-rebuild`, `db-inventory`, `db-backup` | Guarded rebuild; read-only inventory; `pg_dump` under ignored `backend/backups/` |

### Databases

The integration, scientific regression, scale, fault and coverage lanes need the compose database
(`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`, published on `localhost:5532`).
`TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` default to its `fermplot_test`;
an exported pair overrides that, and `DATABASE_URL` is never a fallback. The database
name must start with `test` or `fermplot_test` and use only lowercase alphanumeric
suffixes; pytest derives `fermplot_test_gw0` and `fermplot_test_gw0_template` per worker.

```bash
make ci-integration CI_INTEGRATION_WORKERS=2     # default 6 xdist workers
TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_mine' \
  make ci-integration                            # a private test database
```

Full CI splits the integration suite into eight `Backend integration (K)` jobs.
Each job runs whole files with three workers. The split weighs each file by its
seconds per case. A new file uses the mean.

CI picks the latest successful merge train run with duration records. Each shard
downloads and merges those records before pytest. If the records are unavailable, the
shard uses the checked-in durations.
`CI success` requires a record from every shard. The records must agree on the
full test collection and the file assignment.

Locally, `CI_SHARD=K/N` selects one shard using `backend/tests/integration-durations.json`.
To update that file from a green full run:

```bash
gh run download <run-id> -p 'integration-durations-*' -D <dir>
cd backend && uv run python -m tests.ci_shards merge <dir>/*/*.json
```

`CI_UNIT_WORKERS` (default 4) and `CI_VITEST_WORKERS` (default 4) size the unit and Vitest
lanes. In the graph, each lane runs with `CI_ENV_READY=1` after one `uv sync` for the
combined test, docs, and lint groups and one `bun install`. A standalone lane does that
sync itself.

The integration fixture migrates one template per pytest process. Before each case it
replaces the worker database with a clone, so application code may commit through
independent sessions. `UPLOAD_STORAGE_DIR` points at a temporary directory that the
suite owns. The suite clears it around every case. `FERMPLOT_TEST_UPLOAD_STORAGE_DIR`
substitutes an explicit directory. The suite clears it without deleting it.

`make ci-integration` starts from an empty database. It therefore replays the frozen
baseline through every revision. `backend/tests/test_schema_baseline.py` checks that the
structural rows survive and `alembic check` is clean at head. Alembic refuses a database
that records a revision unknown to the checkout.

`make dev-db-rebuild` refuses to connect unless `ENV=development`, workspace enforcement,
matching application/owner URLs, a known local host and a known development database
name are all explicit. `make db-backup` runs `pg_dump` inside the `fermplot-db` container
so client and server versions match; set `FERMPLOT_DB_CONTAINER=` to use a host client.

PostgreSQL 16 adds a random `\restrict` token to plain schema dumps; strip the `\restrict`
and `\unrestrict` lines before comparing schema fingerprints.

`DEV_DATA_PROFILE=none|minimal|demo|scale` selects the Docker development corpus;
`demo` is the default, also when the variable is empty, and `scale` is never part of CI.
`.github/workflows/clean-clone.yml` starts the development stack from the tracked files
alone, with no `.env`, and checks in Chromium that a demo run's page draws. It runs on
pull requests that change the README, the compose files, `.env.example`, the Dockerfiles
or the demo data loader, and by hand.

## Hosted CI

`.github/workflows/ci.yml` runs on `pull_request` (`opened`, `synchronize`, `reopened`,
`ready_for_review`, `converted_to_draft`), pushes to main and manual dispatch. Change detection reads the
live PR head and draft state before selecting work. Obsolete heads skip validation,
and `Cancel superseded CI runs` cancels same-repository pull-request runs still queued
or running for an older head. Duplicate events for one ready head queue without canceling each other. A draft
keeps only its newest run, which reports `CI success (draft)`.
`CI success` is the required check.

On a failed full CI run, open the `CI success` job summary for failed tests and commands
to repeat them. The report marks a backend test `flaky` if it passes its serial rerun.
The original failure still fails CI. Download the JSON report with
`gh run download <run-id> -n ci-failures`.

Ordinary pull requests run the bounded `make ci-pr` plan in two jobs.
`Pull-request gate integration (core and selected)` runs `test-integration` on its own
runner with Postgres. `Pull-request gate (static, selected tests, core set)` runs the
remaining lanes. Both jobs use the same pull-request event diff, and `CI success`
requires both to pass. Local `make ci-pr` and `make test-changed` run their bounded
lanes together.

The hosted bounded gate installs the backend test and lint groups.
Graphviz and the docs group are required for the ER diagram and Sphinx HTML build.
The full backend job builds both on main and when a merge-train batch selects that job.

The bounded plan runs static checks, the backend core set and tests it selects by import,
up to 30 backend and 25 frontend test files. If backend selection exceeds its cap or
cannot classify the diff, `test-unit` runs the full backend unit suite with
`CI_UNIT_FALLBACK_WORKERS` (default 3). In this case, `test-integration` keeps core plus
its selected and changed test files. Frontend fallback runs the full frontend
unit suite (`ci-frontend-test`).

The gate runs every backend and frontend test file the diff adds or edits, even if
selection exceeds the cap. If a mounted router imports an `app` change, the gate also
runs the pins in the contract-conformance modules for that router's OpenAPI tags.
`conformance_tests` in `scripts/test_sets.py` identifies those tests. This makes a
strict-xfail pin fail before merge if the change fixes it. When more than 6 modules cover
the changed routes, the gate runs every module in `backend/tests/contract_conformance/`.

Migration diffs (`SENSITIVE` in `scripts/ci_changed.py`) run their full lanes on the pull
request. Changes to the gate definition (`GATE_DEFINITION`) run the bounded gate plus the
gate's own test files outside the cap. The merge train runs every lane for those diffs.
Other root script changes run the lane with their tests. Changes to paths no lane reads
run no lanes (agent configuration, prose outside `backend/docs/`, `infra/`,
untested operations scripts).

When the diff can change a scientific result, full execution selects the backend lane.
That lane's integration run executes the scientific profile and checks that it is complete.

`ci.yml` runs the backend dependency audit on pull requests
that change `backend/pyproject.toml` or `backend/uv.lock`, and
`.github/workflows/dependency-audit.yml` runs it weekly on main. Run that workflow on demand with
`gh workflow run dependency-audit.yml --ref <branch>`. It also runs
`bun audit --audit-level=high` in `frontend/`, which fails on a high or
critical advisory in `frontend/bun.lock`. Dependabot's 7-day cooldown in
`.github/dependabot.yml` holds each version update until the release is a week old.

When a pull request changes the golden OpenAPI schema, its gate builds a valid
Schemathesis case for each added or changed operation. It also builds an invalid case
when the operation has a request input that Schemathesis can negate. The diff follows
references to shared schemas. A case-generation error fails the gate. The gate never
sends the cases.

The generative contract-conformance checks run nightly and on manual dispatch, never
on pull requests or main (`.github/workflows/contract-conformance.yml`). When the nightly
run fails, the workflow opens a `contract-conformance` issue or comments on the one
that is already open. It never opens or comments on `main-red`. The next successful
nightly run closes the issue.

Each CI job has a time budget in seconds in `.repo-gates.toml`
(`[ci_budget.jobs."ci.yml"]`). The daily audit (`.github/workflows/ci-audit.yml`)
checks those medians over the last 60 completed pull-request runs and reports
budget overruns in the `CI over budget` issue. The metrics report (`.github/workflows/metrics-report.yml`)
checks progress against configured due dates on Mondays at 15:00 UTC and on manual
dispatch. It reports metrics behind pace or overdue in the `Weekly metrics report` issue.

The coverage workflow (`.github/workflows/coverage.yml`) runs `make coverage` and
`make coverage-frontend` nightly, on manual dispatch and on pull requests that change it
or `.github/codecov.yml`. Its upload job sends both reports to Codecov with GitHub's
OIDC token, so the repository stores no Codecov secret.

Main keeps its active run and newest pending snapshot, covering intervening merges.
Every push to main and every dispatch outside a merge-train batch runs every lane. The
[agent guide](../AGENTS.md#gates-and-ci-workflow) defines the development, merge and repair sequence.
The image publish workflow requires a green CI run on main for the exact commit, or the
merge train's status on it.

The browser journey runs on main and on manual dispatch, including merge-train dispatches.
`CI success` requires it on those runs. Use `make ci-browser-journey` locally with the
Compose database already running.

A pull request with the `queue` label merges through the merge train
(`.github/workflows/merge-train.yml`, `repo-gates train`). The train merges the queued
pull requests whose `CI success` passed, at most five, into a `train/<main sha>` branch
and dispatches CI on it. The batch's diff from its base selects the Backend and
Frontend jobs and the checks within Backend. An empty or unresolved diff or an
unclassified path selects every lane.

That run's last job, `Advance the merge
train`, starts the train workflow again, because GitHub starts no `workflow_run` for a
run the train dispatched. After a successful run, the train merges the pull requests
into main in order. It checks that main's tree matches the tree the run tested. It then
puts a `merge train` commit status on main's new head. Those merges start no main run.

After a failed run with one pull request, the train removes its label and comments
with the run. If the failed run has several pull requests, the train labels each
`queue-suspect` and retests each on its own train. The train removes any pull request
that conflicts with main and leaves a comment.

The train rebuilds after cancellation or when no runner picked up any of the failed
jobs. A push to main or to a batch member during the run also triggers a rebuild.

The `queue-priority` label queues a pull request like `queue` and puts it ahead of the
others. Among priority pull requests, the lowest number goes first. A suspect pull
request still runs alone before them. The train removes both labels when it merges or
removes a pull request.

`ci.yml` also takes a `test_files` input, a JSON array of test files, for the train's
targeted search after a red run (repo-gates#49). This probe uses the pull-request gate's
path-scoped lanes to run only the named files in its tree
(`Merge train probe (named test files)`). It skips every other lane. The train sends the input
(`targeted-input: test_files` in `merge-train.yml`).

### CI runner selection

Each job specifies a GitHub-hosted runner: `ubuntu-24.04`, `ubuntu-latest`, or
`ubuntu-24.04-arm` for the arm64 image builds in `publish-images.yml`.
In `ci.yml`, the browser journey uses `ubuntu-latest` and the other jobs use
`ubuntu-24.04`. The two bounded pull-request gate jobs run on separate
`ubuntu-24.04` runners so integration tests have their own CPU capacity.
Merge-train runs use the full-mode jobs. The backend jobs use `ubuntu-24.04`
for compiler compatibility with `pygraphviz` 1.14.

Maintainer approval applies to a new contributor's first workflow run. A fork pull
request merges through a [carrier branch](ops/fork-pull-requests.md).

### CI recovery

`.github/workflows/ci-recovery.yml` retries failed jobs from a pull-request run's first
attempt once, only if no runner acquired any of the failed jobs. It retries failed jobs
from a main run's first attempt once, regardless of the cause. The recovery job reads
GitHub metadata and reruns the original workflow, which keeps the original PR event
and commit. The job skips train runs, manual cancellations, and runs whose pull request
or branch has a newer head. When a main rerun fails too, the job opens a `main-red` issue.
The `CI success` job of the next green main run closes it.

## Concurrent test runs

[Concurrent test runs](concurrent-test-runs.md) covers database ownership, cleanup and
the limits used by test gates.
