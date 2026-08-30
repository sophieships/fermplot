# Verification Commands

This matrix records commands that are expected to exist and run from the listed
working directory. Prefer these commands over stale notes in old planning docs.

## Local Command Matrix

| Area | Working directory | Command | What it verifies |
| --- | --- | --- | --- |
| Project discovery | repo root | `bash scripts/discover.sh` | Current stack, routes, docs map, and service status |
| Backend lint | `backend` | `uv run ruff check .` | Python lint/docstyle rules configured in `backend/pyproject.toml` |
| Backend unit tests | `backend` | `uv run pytest -m "not integration"` | Backend tests that do not require PostgreSQL |
| Backend docs | `backend/docs/sphinx` | `make html` | Sphinx HTML docs and ER diagram through the backend uv project |
| Frontend lint | `frontend` | `bun run lint` | ESLint/Next lint rules |
| Frontend typecheck | `frontend` | `bun run typecheck` | TypeScript compile checks without emit |
| Frontend unit tests | `frontend` | `bun run test:run` | Vitest tests in CI mode |
| Frontend build | `frontend` | `node node_modules/next/dist/bin/next build` | Next.js production build |
| Frontend Biome check | `frontend` | `bun run check` | Repo-wide Biome formatting and lint checks |
| Local CI | repo root | `make ci` | The whole gate, same lanes as `ci.yml`, scheduled as a parallel dependency graph by `scripts/ci_gate.py`: backend unit/style/doc checks, frontend static/test/build, docs build, Postgres integration lane, dependency audit |
| Local CI, serial | repo root | `make ci-serial` | The same lanes one after another (diagnosis, small machines) |
| Inner loop | repo root | `make test-changed BASE_REF=origin/main` | Impact-selected tests for the diff including uncommitted work (`scripts/test_changed.py`: static import graphs for backend and frontend); unclassifiable inputs run the owning lane. Never merge evidence |
| Changed-lane CI | repo root | `make ci-changed BASE_REF=origin/main` | Run the same path-owned lanes as hosted CI through the lane graph; unknown paths or an unresolvable/empty diff fail open to the full gate |
| Local CI, no services | repo root | `make ci-fast` | The subset of `make ci` that needs neither a database nor the network |
| Local integration CI | repo root | `make ci-integration` | Create the test database if absent, migrate one private template per pytest worker and clone isolated disposable PostgreSQL databases per case; excludes `scale`-marked cases |
| Scale scenarios | repo root | `make ci-scale` | Production-sized data-volume cases (`@pytest.mark.scale`), e.g. the eight-run/52,667-row sandbox reset/bootstrap cycle; not part of `ci` |
| Gate timings | repo root | `make ci-benchmark RUNS=5` / `make ci-timing-report` | Repeated timed full gates (`LABEL=cold` clears caches first) and p50/p95 per lane from `.ci-timings/lanes.ndjson`; budgets in `ci-budgets.json` are report-only |
| Frontend static lane | repo root | `make ci-frontend-static` | Build-arg guard, ESLint and `tsc --noEmit` — the authoritative lint/type check; under the gate the build lane skips Next's repeat of it |
| Local workspace acceptance | repo root | `make acceptance` | Run the guarded backend/frontend persona profile twice and prove exact DB/storage baseline restoration |
| Test DB validation | repo root | `make test-db-check` | Validate `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` without connecting |
| Development DB rebuild | repo root | `make dev-db-rebuild` | Validate, recreate, migrate, seed, and profile-load only the explicit local development target |
| Development DB inventory | repo root | `make db-inventory` | Read-only database identity, migration revision, size, and row estimates |
| Development DB backup | repo root | `make db-backup` | Custom-format container `pg_dump` under ignored `backend/backups/` |
| Local security CI | repo root | `make ci-security` | Backend dependency audit |
| Backend coverage | repo root | `make coverage` | Run backend unit and PostgreSQL integration tests with coverage and write `backend/htmlcov/` |

`bun run check` currently exits successfully with non-blocking warnings in legacy UI and
performance-helper files. Treat new Biome errors as blockers; warning cleanup can be
handled as normal code-quality work.

## CI Mapping

All PR checks live in `.github/workflows/ci.yml`. Draft PR events start no runner jobs;
marking a PR ready starts the first gate, and later pushes to that ready PR rerun it.
`detect-changes` classifies the diff, each job below is gated on the areas it owns, and
`CI success` aggregates them into the one required status check.

| `ci.yml` job | Runs when the diff touches | Canonical commands |
| --- | --- | --- |
| `Backend (unit, integration, security)` | `backend/**`, `docker/backend/**` | `uv run pytest tests -m "not integration"`, guarded integration pytest, `uvx pip-audit` |
| `Frontend (lint, typecheck, unit tests, build)` | `frontend/**`, `docker/frontend/**` | `bun run lint`, `bun run typecheck`, `bun run test:run`, `node node_modules/next/dist/bin/next build` |
| `Docstring style (ruff)` | `backend/app/**`, `backend/pyproject.toml` | `uvx ruff check app/` |
| `Validate Docstring Quality` | `backend/app/models/**` | `uv run python -m scripts.validate_model_docstrings` (shared with `make ci-backend-docs-validate`) |
| `Build Sphinx Documentation` | `backend/docs/**`, `backend/app/models/**`, `backend/app/db/**`, `backend/alembic/versions/**`, `backend/pyproject.toml`, `backend/uv.lock` | `uv run --project ../.. python generate_diagram.py`, `uv run --project ../.. make html` |

Any change under `.github/workflows/` runs every job.

From the repo root, `make ci` runs every lane `ci.yml` runs, as a dependency graph
(`python3 scripts/ci_gate.py --list ci` prints the lanes, their CPU weights and
dependencies); `make ci-serial` runs them one after another and `make ci-fast` is the
subset that needs no service container. Under the graph each lane is invoked with
`CI_ENV_READY=1` after one `uv sync` of the union test/docs/lint groups and one
`bun install`, so lanes never install or uninstall each other's dependency groups.
Run alone, every lane target still performs that same union sync first. The integration lane
needs the compose database up (`docker compose -f docker-compose.dev.yml up -d db`,
published on `localhost:5532`) and the audit lane needs the network. Integration
commands never use `DATABASE_URL` as a fallback: the Makefile defaults both test
URLs to the compose database's `fermplot_test`, and an exported pair overrides
that default:

```bash
make ci                                   # the whole gate
make ci-changed BASE_REF=origin/main      # only diff-owned lanes; fails open
make ci-integration                       # just the Postgres lane, default DSNs
make ci-integration CI_INTEGRATION_WORKERS=2  # override the six-worker default
make ci-scale                             # production-sized scale scenarios, serial
make coverage                             # explicit unit + integration coverage report
TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_mine' \
  make ci-integration                     # a private test database (name must start with test/fermplot_test)
```

The target database name must begin with `test` or `fermplot_test` and contain
only safe lowercase alphanumeric suffixes. Pytest derives worker-private names
such as `fermplot_test_gw0` and `fermplot_test_gw0_template`.
The integration lane defaults to six work-stealing xdist workers (the hosted runner
pins two in `ci.yml`); the unit lane uses `CI_UNIT_WORKERS` (default 4) and Vitest
`CI_VITEST_WORKERS` (default 4). Lower them on a smaller machine; every integration
worker owns both its working database and its migrated template.
`make test-db-reset` drops and recreates that validated target.
`make dev-db-rebuild` is the destructive intent for a disposable local development
database. It fails before connecting unless `ENV=development`, workspace
enforcement, matching application/owner URLs, a known local host, and a known
development database name are explicit.
Migration history is append-only from the frozen baseline: `make ci-integration`
replays that baseline through every revision on an empty database, and
`test_schema_baseline.py` asserts the structural rows survive and `alembic check` is
clean at head. A database stamped with a revision the checkout does not know is refused.
`make db-backup` defaults to the project's `fermplot-db` container so the
`pg_dump` client matches the PostgreSQL server. Set
`FERMPLOT_DB_CONTAINER=` to use a compatible host-installed client instead.

The integration fixture migrates one private template per pytest process, then
replaces the worker database with a PostgreSQL template clone before every case.
Application code may commit through independent sessions without leaking state.
After the suite it leaves a clean clone containing the migrated structural and
reference baseline. `UPLOAD_STORAGE_DIR` points at a suite-owned temporary
directory, which is cleared around every integration case and removed when
pytest exits. Set `FERMPLOT_TEST_UPLOAD_STORAGE_DIR` to use an explicit
validated directory instead; that one is still cleared, but not deleted.

Docker development data is selected explicitly with
`DEV_DATA_PROFILE=none|minimal|demo|scale`; `minimal` is the normal default and
`scale` is never part of routine CI.

PostgreSQL 16 adds a random `\restrict` token to otherwise deterministic plain
schema dumps. Remove the `\restrict` and `\unrestrict` lines before comparing
schema fingerprints across runs.

`make acceptance` uses the same explicit test URLs and never falls back to
`DATABASE_URL`. It is intentionally local-only; see
[`workspace-demo-runbook.md`](workspace-demo-runbook.md) for prerequisites,
coverage, demo rebuild, and operator recovery.
