# Verification commands

Every command below exists and runs from the listed directory. `make help` at the repo
root prints the same target list with one-line descriptions.

## Local

| Area | Directory | Command | Checks |
| --- | --- | --- | --- |
| Project state | root | `bash scripts/discover.sh` | Stack, routes, docs, service status |
| Full gate | root | `make ci` | Every lane `ci.yml` runs, scheduled as a dependency graph by `scripts/ci_gate.py` (`python3 scripts/ci_gate.py --list ci` prints lanes, CPU weights, dependencies) |
| Full gate, serial | root | `make ci-serial` | The same lanes one after another |
| No services | root | `make ci-fast` | The lanes that need neither the database nor the network |
| Diff-owned lanes | root | `make ci-changed BASE_REF=origin/main` | The lanes hosted CI would run for this diff; unknown paths or an empty diff run everything |
| Inner loop | root | `make test-changed BASE_REF=origin/main` | Tests the diff (including uncommitted work) can affect, selected by import graph (`scripts/test_changed.py`); unclassifiable inputs run the owning lane. Not merge evidence |
| Backend | root | `make ci-backend` | Unit tests, ruff, model-docstring validation |
| Backend unit | `backend` | `uv run pytest -m "not integration"` | Tests that need no PostgreSQL |
| Backend lint | `backend` | `uv run ruff check .` | Lint and docstring rules from `pyproject.toml` |
| Focused integration | root | `make test-integration TEST_PATHS=tests/test_runs_api.py` | Selected PostgreSQL tests only; partial evidence, not a complete scientific profile or merge gate |
| Integration | root | `make ci-integration` | Creates the test database if absent, migrates one template per pytest worker, clones a database per case; includes the complete scientific regression profile, excludes `scale` |
| Scientific regression | root | `make ci-scientific` | Independent scalar/specification/unit goldens plus the complete fixed corpus profile and required report inventory; see [scientific regression](scientific-regression.md) |
| Scientific candidate verification | root | `make ci-scientific-candidate-verify` | Verify the exact candidate inventory/content for an explicit invocation without database work; environment setup in [scientific regression](scientific-regression.md) |
| Scientific case debugging | root | `make ci-scientific-case SCIENTIFIC_PYTEST_ARGS='-k CASE_KEY'` | Selected profile cases plus independent goldens; skips complete-profile verification and is not merge evidence |
| Scale | root | `make ci-scale` | `@pytest.mark.scale` cases (production-sized data); not part of `ci` |
| Fault injection | root | `make ci-fault-injection` | The process-level ingestion fault suite, serially (also inside `ci-integration`) |
| Coverage | root | `make coverage` | Unit + integration with coverage; HTML in `backend/htmlcov/` |
| Security | root | `make ci-security` | `pip-audit` on backend dependencies (needs the network) |
| Frontend | root | `make ci-frontend` | Static lane, Vitest, production build |
| Frontend static | root | `make ci-frontend-static` | Build-arg guard, ESLint, `tsc --noEmit` (the build lane skips Next's repeat of it) |
| Frontend tests | `frontend` | `bun run test:run` | Vitest once |
| Frontend build | `frontend` | `node node_modules/next/dist/bin/next build` | The production build as CI and the image build run it |
| Biome | `frontend` | `bun run check` | Formatting and lint; existing warnings in older UI and performance files are not blockers, new errors are |
| Docs | root | `make ci-docs` | ER diagram and Sphinx HTML |
| Compose | root | `make ci-compose` | Production API/worker service definitions and DB budget |
| Acceptance | root | `make acceptance` | Guarded workspace/persona profile, run twice, with baseline restoration checks; needs Bun and both test DSNs (`workspace-demo-runbook.md`) |
| Gate timings | root | `make ci-benchmark RUNS=5`, `make ci-timing-report` | Timed full gates (`LABEL=cold` clears caches); p50/p95 per lane from `.ci-timings/lanes.ndjson`; budgets in `ci-budgets.json` are report-only |
| Test DSNs | root | `make test-db-check`, `test-db-create`, `test-db-reset`, `test-db-migrate` | Validate, create, recreate, migrate the disposable test database |
| Dev database | root | `make dev-db-rebuild`, `db-inventory`, `db-backup` | Guarded rebuild; read-only inventory; `pg_dump` under ignored `backend/backups/` |

### Databases

The integration, scientific regression, scale, fault and coverage lanes need the compose database
(`docker compose -f docker-compose.dev.yml up -d db`, published on `localhost:5532`).
`TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` default to its `fermplot_test`;
an exported pair overrides that, and `DATABASE_URL` is never a fallback. The database
name must start with `test` or `fermplot_test` and use only lowercase alphanumeric
suffixes; pytest derives `fermplot_test_gw0` and `fermplot_test_gw0_template` per worker.

```bash
make ci-integration CI_INTEGRATION_WORKERS=2     # default 6 xdist workers; hosted runner uses 2
TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_mine' \
  make ci-integration                            # a private test database
```

`CI_UNIT_WORKERS` (default 4) and `CI_VITEST_WORKERS` (default 4) size the unit and Vitest
lanes. Under the graph each lane runs with `CI_ENV_READY=1` after one `uv sync` of the
union test/docs/lint groups and one `bun install`; run alone, a lane does that sync itself.

The integration fixture migrates one template per pytest process and replaces the worker
database with a clone before every case, so application code may commit through
independent sessions. `UPLOAD_STORAGE_DIR` points at a suite-owned temporary directory
cleared around every case; `FERMPLOT_TEST_UPLOAD_STORAGE_DIR` substitutes an explicit
directory that is cleared but not deleted.

`make ci-integration` starts from an empty database, so it replays the frozen baseline
through every revision; `backend/tests/test_schema_baseline.py` asserts the structural rows
survive and `alembic check` is clean at head. A database stamped with a revision the
checkout does not know is refused.

`make dev-db-rebuild` refuses to connect unless `ENV=development`, workspace enforcement,
matching application/owner URLs, a known local host and a known development database
name are all explicit. `make db-backup` runs `pg_dump` inside the `fermplot-db` container
so client and server versions match; set `FERMPLOT_DB_CONTAINER=` to use a host client.

PostgreSQL 16 adds a random `\restrict` token to plain schema dumps; strip the `\restrict`
and `\unrestrict` lines before comparing schema fingerprints.

`DEV_DATA_PROFILE=none|minimal|demo|scale` selects the Docker development corpus;
`minimal` is the default and `scale` is never part of CI.

## Hosted CI

`.github/workflows/ci.yml` runs on `pull_request` (`opened`, `synchronize`, `reopened`,
`ready_for_review`) and `push`. Draft PRs start no jobs; marking one ready starts the first
gate and later pushes rerun it. `detect-changes` classifies the diff, each job runs only
when it owns a changed area, and `CI success` is the one required status check. Every
non-draft PR run, every push to main (including documentation-only pushes), and manual
workflow dispatch runs the scientific profile exactly once: inside backend integration
when selected, otherwise through the focused scientific job. A workflow change selects
the full backend and frontend jobs. `make ci-changed` applies the same fallback locally;
`make ci-fast` remains a no-services subset and is not scientific regression evidence.

Jobs run on the self-hosted `fleet` runners on the runner host, selected by the `CI_RUNNER`
repository variable. Self-hosted minutes are free. If the host is down, move CI back to
GitHub-hosted runners with
`gh variable set CI_RUNNER -R sophieships/fermplot-redesign --body ubuntu-latest`.

| Job | Runs when the diff touches | Commands |
| --- | --- | --- |
| Backend (unit, integration, security, docs) | `backend/**`, `docker/backend/**` | `uv run pytest tests -m "not integration"`, guarded integration pytest, `uvx pip-audit` |
| Backend step: Docstring style (ruff) | `backend/app/**`, `backend/pyproject.toml` | `uvx ruff check app/` |
| Backend step: Validate model docstrings | `backend/app/models/**` | `uv run python -m scripts.validate_model_docstrings` |
| Backend steps: Sphinx documentation | `backend/docs/**`, `backend/app/models/**`, `backend/app/db/**`, `backend/alembic/versions/**`, `backend/pyproject.toml`, `backend/uv.lock` | `python generate_diagram.py`, `make html` (both via `uv run --project ../..`) |
| Scientific regression (focused) | Backend job not selected | `make ci-scientific CI_ENV_READY=1` |
| Frontend (lint, typecheck, unit tests, build) | `frontend/**`, `docker/frontend/**` | `bun run lint`, `bun run typecheck`, `bun run test:run`, `node node_modules/next/dist/bin/next build` |

A green `make ci` is the merge evidence when the hosted run does not start (Actions
spending limit).

### Focused backend loop

`make test-changed` follows application imports through shared test helpers, including
relative imports. Shared-fixture edits and unmapped application changes run the owning
lane. Selected integration files use `make test-integration TEST_PATHS=...`; selected
files containing no unit cases still proceed to their integration checks.

The focused target requires explicit paths and prepares scientific comparison output
without claiming a complete profile. It excludes scale and Linux containment cases as
the native full integration lane does. `make ci-changed` and the final `make ci` retain
the complete scientific verification and required containment checks.
