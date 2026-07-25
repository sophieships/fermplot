# Verification Commands

Last reviewed: 2026-05-08.

This matrix records commands that are expected to exist and run from the listed
working directory. Prefer these commands over stale notes in old planning docs.

## Local Command Matrix

| Area | Working directory | Command | What it verifies |
| --- | --- | --- | --- |
| Project discovery | repo root | `bash scripts/discover.sh` | Current stack, routes, docs map, and service status |
| Backend lint | `backend` | `uv run ruff check .` | Python lint/docstyle rules configured in `backend/pyproject.toml` |
| Backend unit tests | `backend` | `uv run pytest -m "not integration"` | Backend tests that do not require PostgreSQL |
| Backend docs | `backend/docs/sphinx` | `make html` | Sphinx HTML docs and ER diagram through the backend uv project |
| Frontend lint | `frontend` | `npm run lint` | ESLint/Next lint rules |
| Frontend typecheck | `frontend` | `npm run typecheck` | TypeScript compile checks without emit |
| Frontend unit tests | `frontend` | `npm run test:run` | Vitest tests in CI mode |
| Frontend build | `frontend` | `npm run build` | Next.js production build |
| Frontend Biome check | `frontend` | `npm run check` | Repo-wide Biome formatting and lint checks |
| Local CI | repo root | `make ci` | Backend unit/style/doc checks, frontend checks, and docs build |
| Local integration CI | repo root | `make ci-integration` | Reset, migrate, and test only an explicitly named disposable PostgreSQL database |
| Local workspace acceptance | repo root | `make acceptance` | Run the guarded backend/frontend persona profile twice and prove exact DB/storage baseline restoration |
| Test DB validation | repo root | `make test-db-check` | Validate `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` without connecting |
| Development DB inventory | repo root | `make db-inventory` | Read-only database identity, migration revision, size, and row estimates |
| Development DB backup | repo root | `make db-backup` | Custom-format container `pg_dump` under ignored `backend/backups/` |
| Local security CI | repo root | `make ci-security` | Backend dependency audit |

`npm run check` currently exits successfully with non-blocking warnings in legacy UI and
performance-helper files. Treat new Biome errors as blockers; warning cleanup can be
handled as normal code-quality work.

## Before/After Command Table

| Surface | Before PR3 | After PR3 |
| --- | --- | --- |
| Sphinx docs | `cd backend/docs/sphinx && make html` used bare `python`/`sphinx-build`, so it failed unless the caller manually activated the backend environment. | The Makefile resolves `uv run --project ../..` for Python and Sphinx, so the documented directory-local command works. |
| Frontend CI | Workflow name claimed lint, typecheck, and unit tests, but it only ran lint and tests. | CI runs lint, typecheck, unit tests, and production build. |
| Frontend build | `npm run build` failed before app compilation because Webpack rejected an empty string inherited in `watchOptions.ignored`. | `next.config.ts` sets explicit watch ignores for `node_modules`, `.git`, `.next`, and performance results. |
| Frontend Biome check | `npm run check` reported existing formatting/import-order blockers. | The repo-wide Biome check exits successfully; current warnings are non-blocking. |

## CI Mapping

| Workflow | Canonical commands |
| --- | --- |
| `.github/workflows/ci-backend.yml` | `uv run pytest --cov=app --cov-report=term-missing --cov-report=html tests -m "not integration"` and integration pytest with coverage append |
| `.github/workflows/ci-frontend.yml` | `bun run lint`, `bun run typecheck`, `bun run test:run`, `node node_modules/next/dist/bin/next build` |
| `.github/workflows/docs-build.yml` | `uv run --project ../.. python generate_diagram.py`, `uv run --project ../.. make html` |
| `.github/workflows/backend-docstyle.yml` | `uvx ruff check app/` |
| `.github/workflows/docs-validate.yml` | Inline model docstring validation under `uv run python` |

From the repo root, `make ci` runs the local equivalents that do not require a
service container. Integration commands never use `DATABASE_URL` as a fallback.
Set both explicit test URLs before running them:

```bash
export TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test'
export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
make test-db-check
make ci-integration
```

The target database name must match `^(test|fermplot_test)(_[a-z0-9]+)?$`.
`make test-db-reset` drops and recreates that validated target. No Make target
resets the development database; inspect and back it up first, then use a
separately reviewed operator procedure for any destructive development reset.
`make db-backup` defaults to the project's `fermplot-db` container so the
`pg_dump` client matches the PostgreSQL server. Set
`FERMPLOT_DB_CONTAINER=` to use a compatible host-installed client instead.

The integration fixture recreates and migrates the database before every
integration case because application code commits through independent sessions.
After the suite it leaves the Alembic schema plus the reference rows inserted by
migrations (`units`, `measurement_types`, `roles`, `system_settings`, and the
single `audit_chain_head` row). All case-owned rows are absent. Both current and
legacy upload environment variables point to a suite-owned temporary directory,
which is cleared between cases and removed when pytest exits.

PostgreSQL 16 adds a random `\restrict` token to otherwise deterministic plain
schema dumps. Remove the `\restrict` and `\unrestrict` lines before comparing
schema fingerprints across runs.

`make acceptance` uses the same explicit test URLs and never falls back to
`DATABASE_URL`. It is intentionally local-only; see
[`workspace-demo-runbook.md`](workspace-demo-runbook.md) for prerequisites,
coverage, demo rebuild, and operator recovery.
