# fermPlot — Agent Guide

`CLAUDE.md` imports this file via `@AGENTS.md`. Edit this file, never `CLAUDE.md`.
Prefer reusing and simplifying existing abstractions over parallel code paths. Where this
guide disagrees with source code, follow source code and update this file.

## Gates and CI workflow

- Run `Makefile` targets (`make help` lists common targets): `make ci-fast` (no services),
  `make test-changed BASE_REF=origin/main` (diff-selected inner loop), and
  `make ci-pr BASE_REF=origin/main` / `make ci` (require Compose DB:
  `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`).
- Test targets use guarded disposable per-checkout databases (`TEST_DATABASE_URL` and
  `TEST_MIGRATION_DATABASE_URL` required; never point at dev/prod). Overlapping runs
  refuse before reset. Avoid `make test-db-prune PRUNE_ARGS='--all-test-databases --yes'`
  while other worktrees are active.
- PRs run static checks, `core`, selected tests and affected scientific `reference` files.
  A `backend/` change runs every product unit test, but integration stays bounded. Use
  `make test-integration TEST_PATHS=...` for missed cases. Frontend diffs check the build
  and bundle budget, with full Vitest fallbacks in parallel jobs. Migrations, a changed
  `DATA_GENERATION` value, request inputs newly required by an existing API operation, and
  trains take full lanes. See `scripts/ci_changed.py`, `scripts/ci_sensitive.py` and
  `scripts/test_changed.py`.
- Mark tests of CI, ops, lint or `scripts/` code that import no `app` module
  `pytest.mark.tooling` (`make test-tooling`), plus `pytest.mark.tooling_tree` if they read
  the backend or frontend sources. A PR runs them when it changes `TOOLING_INPUTS`
  (`scripts/ci_job_inputs.py`); full runs always do.
- Keep PRs in **draft** while iterating; push and check `gh pr checks` instead of running
  full suites locally, and end your turn when only CI is running. `main`'s state never
  blocks a PR (failed jobs rerun once). A draft's green `CI success` is the gate: CI runs
  once per head, and marking ready starts no run.
- Auto-merge is off. Leave `queue` off while reviews or owner decisions are open. Once
  `CI success` is green and review is complete, mark ready, then label (a label on a draft
  does not board the train): `gh pr ready <n> && gh pr edit <n> --add-label queue`. Use
  `queue-priority` only for CI/train repairs. Remove `queue` before pushing re-review changes.
- **Stacked PRs:** target the parent branch. When the parent merges first, retarget with
  `gh pr edit <n> --base main` **before** merging `main` into the child, then re-apply
  `queue`.
- Open `main-red` or scheduled-workflow failure issues take top priority; independent PRs
  still merge. Manual `gh workflow run ci.yml --ref <branch>` runs at most twice per
  workflow change (never on `main`/`train/*` or publish/deploy workflows); never add
  temporary workflow files. Run `ci.yml` (`make ci-scale`) before releases or after
  ingestion, corpus-loading, reset, or measurement-lineage changes.
- `scripts/metrics-baseline.json` ratchets downward only (`make metrics-baseline`).
  Loosening a metric or CI budget in `.repo-gates.toml` requires the `ratchet-loosen`
  label (with PR-body justification) and a push. Lowering budgets via
  `repo-gates ci-audit --workflow ci.yml --update` needs no label.

## Cross-model reviews

- **Freeze scope before Round 1:** state 3–5 acceptance criteria up front; reviews check
  correctness against criteria and contracts without expanding scope.
- **Max 2 rounds per PR:** Round 1 reviews the full diff; Round 2 runs only after
  substantive Round 1 edits. No Round 3 without explicit user sign-off.
- **2-question blocker filter:** a finding blocks merge only if it passes **Realism**
  (plausible lab data, user actions, or real system states — not extreme inputs like
  `>10^12` dynamic range, subnormals, or `<10^-6` SD ties) and **Proportionality** (fix is
  smaller and cleaner than a simple refusal or documented limit). Other findings become
  follow-up issues or fixtures. New production code must also pass this Realism and
  Proportionality check before merging. Any numerical change must state its maximum effect
  on a reported number and the plausible inputs that trigger it.
- **No silent escalation (defer by default):** never add unplanned subsystems, new UI/API
  surfaces, or contract shifts during review, and never more than double the production
  diff on your own. Leave a truly blocked PR off `queue`, finish unblocked work, and batch
  trade-offs at run end. Autonomous runs stay within their brief.

## Public text

- Commits, PR/issue titles and bodies, comments, and tracked files are public: never
  include local file paths, private notes, session IDs, transcripts, hostnames, usernames,
  or cloud account IDs.
- Validate PR bodies before posting with
  `uvx --from git+https://github.com/sophieships/repo-gates@<sha> repo-gates public-text --file body.md`
  (`version` in `.repo-gates.toml`). Allowlisting placeholders requires `ratchet-loosen`;
  never allowlist real private data.

## Migrations and ratchets

Every codebase migration needs a lint rule rejecting the old form, a shrinking baseline or
allowlist (lowered in the same commit that removes sites), and a tracking issue or codemod:

- **#53 (OpenAPI response types):** `fermplot/no-handwritten-response-schema` rejects new
  response schemas in `frontend/src/lib/api/`; use generated types in
  `openapi.d.ts`, keep Zod for user input/stored docs/transforms, and run
  `cd frontend && bun run lint:prune-suppressions`.
- **#128 (Coded refusals):** `make lint-http-exceptions` rejects new `HTTPException` raises
  in `backend/app`; prune `backend/http-exception-allowlist.txt` as scopes convert to
  `Refusal`.
- **#659 (Shared test helpers):** `make metrics-ratchet` rejects a net increase in lines
  that import `backend/tests/test_*.py` modules from other tests or support files. Put
  shared helpers in focused `*_fixtures.py` or `*_support.py` modules and lower
  `backend.test_module_imports` with `make metrics-baseline`.

## Core invariants

Read `docs/architecture.md`, `docs/scientific-methods.md`, `docs/statistical-methods.md`,
relevant source modules, and machine-checked manifests under `docs/contracts/` before
changing scientific calculations, quality rules, curation, comparison, or ownership; update
methods docs and JSON manifests in the same PR.

- **Workspace boundary:** workspaces own private data; metrics, units, organisms, species,
  roles, and settings are global. `X-Workspace-ID` is the sole workspace selector (never
  request bodies). Hidden workspaces/objects return generic `404`; insufficient roles may
  return `403 workspace_permission_denied` before lookup. Enforce same-workspace lineage
  in PostgreSQL constraints/triggers, not only Python.
- **Schema migrations:** preserve lab data from the first dataset. A self-hosted upgrade
  must migrate a copy and refuse incompatible data generations (see `docs/self-host.md`).
  Alpha's DB is rebuildable only while it holds no real user
  accounts or manual uploads (leave alpha access requests unapproved). Once a real user
  exists, copy rows to `<table>_quarantine` before destructive revisions and ship
  `NOT NULL` backfills in the same revision. Migrations changing `samples`, `sample_imports`,
  `run_events`, `assay_results` or `measurement_channels` must migrate the corresponding JSON payloads in
  `removed_source_rows` and test restoration of a pre-migration row. Add new Alembic revisions on head noting in
  the docstring whether alpha needs a corpus reload; renumber sibling revisions on the
  same parent instead of merging. Never edit `backend/alembic/baseline/`, merged
  revisions, or `alembic_version`. When retiring old per-revision migration tests, keep
  single-head, forward-upgrade, and ORM-model-match checks. Bump `DATA_GENERATION`
  (`backend/app/core/data_generation.py`) whenever a release cannot read prior data so
  `scripts/ops/deploy.sh` forces a slot rebuild.
- **Scientific reproducibility:** cite the published method in `docs/scientific-methods.md`
  or `docs/statistical-methods.md` and add `@pytest.mark.reference` tests for new or
  changed calculations. When a regression baseline changes, bump the corresponding version
  constant (`EVALUATOR_VERSION`, `BALANCE_METHODS`, `RESOLVER_VERSION`,
  `BALANCE_RESOLVER_VERSION`, `INDEPENDENT_MODEL_VERSION`, `STUDY_MODEL_VERSION`, or
  `COMPARISON_CALCULATION_VERSION`).

## Code conventions

- **Write paths:** use `run_scoped_command` (`api/command_routes.py`) for workspace writes
  and `run_global_command` (`services/global_commands.py`) for platform/credential writes
  (`make lint-session-commits` enforces `backend/session-commit-allowlist.txt`).
- **Comments and docstrings:** follow `.claude/skills/code-comments/SKILL.md` (no
  restatement comments; non-obvious constraints only; Google-style Python docstrings for
  non-obvious public/scientific APIs).
- **UI copy:** heading and controls only; omit helper text unless preventing a destructive
  mistake, format/bound error, or disabled-control confusion (`eslint-disable-next-line`
  naming which). Use `sr-only` for Radix dialog descriptions.
- **Exceptions, deletions, TypeScript:** catch only to recover/translate (`# noqa: BLE001`
  with reason when required); leave no compatibility shims, tombstone comments, or tests
  for deleted symbols; never use TypeScript `any`.
- **Tests:** assert behavior via public APIs, DB state, or rendered output — never assert
  constants against literals (`make lint-review-rules`), enum values, or generated SQL.
  Keep completeness guards and put shared doubles/factories in `backend/tests/conftest.py`.
  Test a calculation, conversion or validation rule once, on the function that owns it, and
  check the HTTP wiring once per route family. A rule many routes share (authorization,
  replay, preconditions) gets one test plus an inventory test that every route uses it.
  Pick one tier, and copy patterns from these canonical exemplars, never from
  allowlisted/suppressed legacy test files:
  - *Reference* (`pytest.mark.reference`, published numbers):
    `backend/tests/test_published_closure_arithmetic.py`.
  - *Pure unit* (no database, no mocks):
    `backend/tests/test_measurement_channel_validation.py`.
  - *Real-Postgres boundary* (`pytest.mark.integration`, plus `core` for authorization,
    lineage and contracts): `backend/tests/test_access_requests_api.py`.
    `make lint-fake-db-doubles` rejects fake ORMs, SQLite copies of production tables, mocked
    sessions and patched `app` internals.
  - *UI*: Vitest with `stubApiFetch` and `renderApp` (`study-results-effects-equipment.test.tsx`
    in `frontend/src/features/experiments/__tests__/`), and Playwright for whole journeys
    (`frontend/e2e/runs.spec.ts`).
- **Plans, commits, issues:** keep plans in `spec`-labeled issues or temporary files
  deleted before merge; use atomic conventional commits (`type(scope): subject`); use `gh`
  with triage labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`,
  `wontfix`) and include one cleanup task from #659 per batch of `ready-for-agent` lanes.
