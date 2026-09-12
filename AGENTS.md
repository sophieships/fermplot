# fermPlot — Agent Guide

`AGENTS.md` is the single source of agent guidance. Claude Code reads it via the
`@AGENTS.md` import in `CLAUDE.md` — edit only this file, never `CLAUDE.md`.

For current state run `bash scripts/discover.sh`. Setup lives in
`README.md`, `backend/README.md`, `frontend/README.md`, `docker/README.md`; the docs
index is `docs/README.md`.

## Gates

- `make ci` — the whole gate, the same lanes as `.github/workflows/ci.yml`: backend
  unit + ruff + model-docstring validation, frontend static/test/build, Sphinx docs,
  the Postgres integration lane and the dependency audit. `scripts/ci_gate.py` runs
  them as a dependency graph (one dependency sync per ecosystem, cheap checks first,
  independent lanes concurrent within a CPU budget, grouped logs, per-lane timings in
  `.ci-timings/`), warm ≈ 1 minute on a 12-core host. Needs the compose database
  (`docker compose -f docker-compose.dev.yml up -d db`, port 5532) and the network;
  `make ci-fast` is the no-services subset, `make ci-serial` the same lanes one after
  another. A green `make ci` is the merge evidence when the hosted run does not
  start (Actions spending limit).
- `make ci-changed BASE_REF=origin/main` — the branch-aware gate shared with hosted
  path classification. Unknown paths and empty or unresolvable diffs run everything.
  Frontend-only and documentation-only selections still run `ci-scientific`; backend
  selections run the same profile once inside `ci-integration`. `make ci` remains the
  unconditional release/merge gate.
- `make ci-scientific` — the fixed scientific corpus plus independent scalar,
  specification and unit goldens, using both guarded test DSNs. Required per-case
  actuals, metadata and diff reports live under `.scientific-regression/`; incomplete
  profiles fail. `make ci-scientific-case SCIENTIFIC_PYTEST_ARGS='-k CASE_KEY'` is for
  partial debugging only. `ci-fast` does not run this database-backed profile. Review
  and candidate instructions: `docs/scientific-regression.md`.
- `make ci-scale` — the production-sized data-volume scenarios (`@pytest.mark.scale`,
  excluded from `ci`/`ci-integration`). Run it before a release and after any change to
  the ingestion, corpus-loading, reset, or measurement-lineage paths. A scale-marked
  test exists only beside a small deterministic test of the same contract; nothing is
  moved there merely for being slow. `make ci-benchmark RUNS=5` times the full gate.
- Keep PRs draft while iterating: batch changes behind local `make ci-changed`, run
  `make ci` once before the final push, then mark the PR ready. Hosted CI starts on
  `ready_for_review` and reruns after later pushes to a ready PR; avoid using repeated
  pushes or manual dispatches as the inner test loop because every job rounds up.
- `make ci-response-containment` — the Linux response runtime suite (`@pytest.mark.containment`):
  pidfd child identity, parent loss, cancellation, deadlines and slot retention. Part of
  `make ci` and of the hosted gate; excluded from `make ci-fast` because it needs Docker.
  Each invocation owns a UUID-named image, container, upload volume and
  `_containment_<uuid>` test database. The guarded launcher preserves both explicit DSNs'
  credentials and query parameters, translates loopback to the container host gateway,
  and removes only its own resources. Native integration excludes this marker;
  a skipped native case is not containment evidence.
- `make acceptance` — guarded local acceptance, runs twice. Needs Bun plus both test DSNs.
- Run Makefile targets, not the commands they wrap (`make help` lists them); do not
  hand-roll `cd frontend && ...` chains.
- The frontend production build goes through Node, not `bun run build`, so it matches
  `docker/frontend/Dockerfile` (see #440, the `ci-frontend-build` target).

## Workspace model — read before touching any data path

- Workspaces own private product data. Metrics, units, roles, and settings stay global.
  Locked: `docs/contracts/workspace-ownership.md`; per-writer duties:
  `docs/contracts/workspace-writer-inventory.md`.
- `X-Workspace-ID` is the **sole** request workspace selector. The server resolves
  context; a request body can never choose an owner (`get_authorization_context` in
  `backend/app/core/authorization.py`, which calls `resolve_workspace_context` in
  `backend/app/core/auth.py`).
- Fixed outcomes: malformed UUID `422`; multiple active memberships with no selection
  `409 workspace_context_required`; unknown / inactive / archived / quarantined /
  non-member workspace, and any hidden or mixed-workspace object, a **generic `404`** —
  never leak existence (`_active_workspace` and `workspace_not_found` in
  `backend/app/core/authorization.py`).
- Insufficient permission on a *visible* object is `403 workspace_permission_denied`.
  Order: viewer < technician < scientist < admin (`WORKSPACE_ROLE_LEVEL` in
  `backend/app/core/authorization.py`).
- Direct-owner columns are NON-NULL since the frozen schema baseline:
  experiments, runs, uploaded_files, data_sources, measurements, analysis_runs,
  curation_actions. A new writer without a workspace fails at insert.
- Same-workspace lineage is enforced in the database (composite FKs + deferrable
  constraint triggers). App-level checks improve messages; they are never the only
  enforcement.
- Migration history is append-only from the frozen baseline `pre_user_20260827_01`.
  A schema change is a new revision file that preserves existing rows; the baseline
  files are hash-pinned and never edited, and the baseline refuses to downgrade.
- Every OpenAPI operation must be classified in `workspace-route-permissions.json`;
  a contract test fails when a route is added or removed without updating it
  (`docs/contracts/workspace-route-permissions.json`).

## Test databases: two DSNs, always explicit

- Both `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` are required. There is no
  fallback to ambient `DATABASE_URL` (`validate_test_database_environment` in
  `backend/app/db/test_database.py`, raising through `_required`). The Makefile supplies the compose
  database (`…@localhost:5532/fermplot_test`) as the default for both when neither
  is exported — a test-named target, never the development one — and strips them
  from the unit lane so an exported pair cannot flip it into integration mode.
- They must target the same host/port/database, and that target must not collide with
  a configured `DEVELOPMENT_DATABASE_URL` or `DEMO_DATABASE_URL`
  (the `_CONFIGURED_NON_TEST_URLS` check in `validate_test_database_environment`).
- Use `make test-db-check` / `test-db-reset` / `test-db-migrate`. Never point the test
  lane at a product database.
- One run fans the base out into siblings: `derive_worker_database_configs` names
  `<base>` and `<base>_template` for a serial run and `<base>_gw<N>` plus
  `<base>_gw<N>_template` for each xdist worker, and tests derive further databases
  from the worker one through `for_sibling_database` (`_stale`, `_forward`, and the
  other per-case suffixes). `make test-db-prune` drops those siblings and keeps the
  base, which `make test-db-reset` already owns; `ci-integration` runs it as its last
  step, so a failed run keeps its worker databases for a post-mortem.
  `PRUNE_ARGS='--all-test-databases'` lists every disposable test database on the
  server with its size and drops nothing until `--yes` is added — that sweep also
  takes the bases other worktrees are using.

## Schema changes are append-only migrations

The baseline froze on 2026-08-27: `backend/alembic/versions/0001_pre_user_baseline.py`
replays `backend/alembic/baseline/{schema,structural_rows}.sql` (git tag
`schema-baseline-pre_user_20260827_01`) and `tests/test_schema_baseline.py` pins both
files' hashes. Beta holds real accounts, so a schema change is a new Alembic revision
that revises the current head, keeps existing rows valid (backfill in the same revision
when a new column needs values), and passes `make ci-integration`, which upgrades the
frozen baseline through every revision and runs `alembic check`. Never edit the
baseline files or a merged revision, and never hand-edit `alembic_version` on a durable
database. `make dev-db-rebuild` still resets a disposable local database; a pull that
adds a revision only needs `uv run alembic upgrade head`. Policy and how-to:
`docs/pre-v0-1-migration-policy.md`.

## Contracts are locked

`docs/contracts/` holds locked decisions. Read the relevant one before any metric,
quality, curation, comparison, or ownership work. Amend by appending a dated section —
never edit an original decision. Example: the "Workspace amendment (2026-07-17)"
section of `docs/contracts/metric-identity.md`.

That protects **decisions**, not delivery scaffolding. Framing that only says when or
how a decision was shipped — future tense, PR numbers, migration revision IDs — is
editable in place, and should be rewritten to describe the delivered system rather than
amended with a note saying it already shipped. Changing what a contract *requires* is
still append-only.

## Code standards

- TypeScript strict, no `any`, Zod-validate external data, Server Components by default.
- Files: `component-name.tsx`, `use-hook-name.ts`, `[domain].types.ts`, `[domain].schema.ts`.
- Comments and docstrings: `.claude/skills/code-comments/SKILL.md`.
- Conventional commits (`type(scope): subject`, imperative, under 50 characters), one
  logical change per commit.
