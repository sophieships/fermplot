# Verification Commands

Last reviewed: 2026-05-08.

This matrix records commands that are expected to exist and run from the listed
working directory. Prefer these commands over stale notes in old planning docs.

## Local Command Matrix

| Area | Working directory | Command | What it verifies |
| --- | --- | --- | --- |
| Project discovery | repo root | `bash scripts/discover.sh` | Current stack, routes, docs map, and service status |
| Backend lint | `backend` | `uv run ruff check .` | Python lint/docstyle rules configured in `backend/pyproject.toml` |
| Backend tests | `backend` | `uv run pytest` | Backend unit and integration tests that can run in the local environment |
| Backend docs | `backend/docs/sphinx` | `make html` | Sphinx HTML docs and ER diagram through the backend uv project |
| Frontend lint | `frontend` | `npm run lint` | ESLint/Next lint rules |
| Frontend typecheck | `frontend` | `npm run typecheck` | TypeScript compile checks without emit |
| Frontend unit tests | `frontend` | `npm run test:run` | Vitest tests in CI mode |
| Frontend build | `frontend` | `npm run build` | Next.js production build |
| Frontend Biome check | `frontend` | `npm run check` | Repo-wide Biome formatting and lint checks |
| Local CI | repo root | `make ci` | Backend unit/style/doc checks, frontend checks, and docs build |
| Local integration CI | repo root | `make ci-integration` | Postgres-backed backend migration and integration tests |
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
| `.github/workflows/ci-frontend.yml` | `bun run lint`, `bun run typecheck`, `bun run test:run`, `bun run build` |
| `.github/workflows/docs-build.yml` | `uv run --project ../.. python generate_diagram.py`, `uv run --project ../.. make html` |
| `.github/workflows/backend-docstyle.yml` | `uvx ruff check app/` |
| `.github/workflows/docs-validate.yml` | Inline model docstring validation under `uv run python` |

From the repo root, `make ci` runs the local equivalents that do not require a
service container. Use `make ci-integration` when a local Postgres instance is
available with `DATABASE_URL` set appropriately.
