# fermPlot — Agent Guide

`CLAUDE.md` imports this file via `@AGENTS.md`. Edit this file, never `CLAUDE.md`.
Maintain code quality and structural coherence across the repository; prefer reusing and
simplifying existing abstractions over adding parallel code paths. Where this guide disagrees
with the source code, follow the source code and fix this file.

## Gates and CI workflow

- Run `Makefile` targets instead of raw commands (`make help` lists all targets).
  - `make ci-fast`: static checks and tests requiring no services.
  - `make test-changed BASE_REF=origin/main`: local equivalent of the PR diff selection.
  - `make ci-pr BASE_REF=origin/main` and `make ci`: pull request and full gates; both
    require the Compose database (`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`).
- Test and CI targets run against guarded, disposable per-checkout test databases. Run and
  rerun them freely. Overlapping runs against the same database refuse before resetting it.
  Require both `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL`; never point them at a
  development or production database. Avoid `make test-db-prune PRUNE_ARGS='--all-test-databases --yes'`
  while other worktrees are active, because it drops every checkout's test database on the server.
- `CI success` splits the bounded `make ci-pr` gate across two integration jobs and one
  static/unit/frontend job. It runs static checks, `core` and diff-selected tests (up to
  30 backend and 25 frontend files). Added or modified test files always run outside the
  caps.
- If either import graph exceeds its cap or cannot map an input, that side runs its
  full unit suite. Unmapped inputs keep other backend selections within the cap.
  Over the cap, integration keeps `core`, contract pins, direct fixture readers,
  scientific reference suites, analysis scoring and edited test files.
  Gate tests also run outside the cap.
  Run targeted integration tests with `make test-integration TEST_PATHS=...` when a cap triggers.
- The bounded gate reports unknown repository paths and keeps the other selections.
  Hosted CI also runs the synthetic data tests for unknown paths.
  Unknown paths select all lanes on the merge train and in `make ci-changed`.
- Migration diffs (`SENSITIVE` in `scripts/ci_changed.py`) run full lanes on the PR.
  Gate-definition diffs (`GATE_DEFINITION`) run the bounded gate plus gate tests on the PR
  and full lanes on the merge train.
- Mark cross-cutting invariants with `pytest.mark.core`. These cover workspace visibility,
  ownership and lineage, shared command guarantees, API contracts, and test-database safety.
  Mark scientific baselines and numeric reference cases with `pytest.mark.reference`. The
  bounded gate selects their files outside the cap when a diff changes the scientific import
  graph or its case inputs.
- Keep PRs in **draft** while iterating. Push and inspect `gh pr checks` and the run summary
  instead of running full suites locally; when only CI is running, end the turn. `main`'s state
  never blocks a PR—a red `CI success` means the PR itself is broken (failed jobs rerun once
  automatically). Mark the PR ready once `CI success (draft)` is green, which runs the pre-merge
  `CI success` check. If `gh pr checks` shows only `skipping` after `Detect changed areas`, toggle
  `gh pr ready --undo && gh pr ready`.
- Auto-merge is off (`gh pr merge --auto` fails). Leave `queue` off while a review or owner
  decision is open. Once `CI success` is green and review is complete, add the `queue` label
  (`gh pr edit <n> --add-label queue`). The merge train batches up to five queued PRs, runs
  combined-diff lanes, and merges on green (removing `queue` and commenting if a PR conflicts or
  fails). Use `queue-priority` only for CI or train repairs. Remove `queue` before pushing changes
  that need re-review.
- For stacked PRs, target the parent's branch as base. If the parent merges first, retarget
  with `gh pr edit <n> --base main` **before** merging `main` into the child, then re-apply
  `queue`.
- An open `main-red` issue (from `.github/workflows/ci-recovery.yml`) or scheduled-workflow
  issue (`CI over budget`, nightly failures) takes top priority; independent PRs still merge.
- All CI jobs run on GitHub-hosted runners.
  Manual workflow checks (`gh workflow run ci.yml --ref <branch>`) run at most twice per
  workflow change, only for workflows outside PR CI, never on `main` or `train/*`, and never for
  workflows that publish, deploy, or write stored data. Never add temporary workflow files.
- `make ci-scale` runs on full CI runs with backend changes. Run `gh workflow run ci.yml --ref <branch>`
  before a release or after changes to ingestion, corpus loading, reset, or measurement lineage.
- `scripts/metrics-baseline.json` ratchets downward only (`make metrics-baseline`). Loosening
  a metric or CI job budget in `.repo-gates.toml` requires the `ratchet-loosen` label applied
  by the orchestrator after inspecting the diff, with justification in the PR body, followed by
  a push. Lowering budgets via `repo-gates ci-audit --workflow ci.yml --update` needs no label.

## Cross-model reviews

- **Freeze scope before Round 1:** state 3–5 concrete acceptance criteria up front. Reviews
  check correctness against those criteria and existing contracts; they do not expand PR scope.
- **Max 2 rounds per PR:** Round 1 reviews the full diff. Round 2 runs only after substantive
  Round 1 edits and checks those fixes for regressions. No Round 3 without explicit user
  sign-off.
- **2-question blocker filter:** a finding blocks merge only if it passes both **Realism**
  and **Proportionality**. Realism requires a trigger on plausible lab data, user actions, or
  real system states—not only extreme inputs (`>10^12` dynamic range, subnormals, `<10^-6` SD
  ties). Proportionality requires a fix smaller and cleaner than the problem, rather than a
  case where a simple domain refusal or documented limit is better. Findings failing either
  question become a follow-up issue or fixture, not a blocker.
- **No silent escalation (defer by default):** never add an unplanned subsystem, new UI/API
  surface, or contract/policy shift to satisfy review feedback. Never more than double the PR's
  production diff during review on your own. For non-blockers on core realistic criteria, add a
  simple guard or refusal if trivial, or file a follow-up issue and keep shipping. If a finding
  truly blocks merge, leave only that PR off `queue`, finish all other unblocked work, and
  batch the trade-off at run end. Autonomous multi-PR runs stay within their initial brief;
  newly discovered side problems become backlog issues rather than chained PRs.

## Public text

- Commits, PR/issue titles and bodies, comments, and tracked files are public. Never include
  local file paths, private note links, local session IDs, transcripts, hostnames, usernames,
  or cloud account IDs. Use placeholders (`<build-host>`) or describe evidence without private
  identifiers.
- `make public-text` and the pre-commit/commit-msg hooks run `repo-gates public-text`. Check
  PR bodies before posting with `uvx --from git+https://github.com/sophieships/repo-gates@<sha> repo-gates public-text --file body.md`,
  using `version` from `.repo-gates.toml`. Allowlisting a placeholder in `.repo-gates.toml`
  requires `ratchet-loosen`; never allowlist real private data.

## Migrations and ratchets

A codebase migration requires three parts: a lint rule rejecting the old form, a ratchet
baseline or allowlist that only shrinks, and a tracking issue or codemod. Lower the baseline
in the same commit that removes sites.

- **#53 (OpenAPI response types):** `fermplot/no-handwritten-response-schema` rejects custom
  response schemas in `frontend/src/lib/api/`. Use generated types from
  `frontend/src/lib/api/generated/openapi.d.ts`, keep runtime Zod checks for user input,
  stored documents, and transformations, and run `cd frontend && bun run lint:prune-suppressions`
  after removing sites.
- **#128 (Coded refusals):** `make lint-http-exceptions` rejects new `HTTPException` raises or
  subclasses in `backend/app`. Remove a scope from `backend/http-exception-allowlist.txt` when
  its last site converts to `Refusal`.

## Core invariants

Read `docs/architecture.md`, `docs/scientific-methods.md`, `docs/statistical-methods.md`,
the relevant source modules, and any machine-checked manifests under `docs/contracts/`
before modifying scientific calculations, quality rules, curation, comparison, or workspace
ownership. Keep the methods docs and JSON manifests updated when behavior changes.

- **Workspace boundary:** Workspaces own private product data; metrics, units, organisms,
  species, roles, and settings are global. `X-Workspace-ID` is the sole workspace selector;
  request bodies never choose an owner. Hidden workspaces or objects return generic `404`;
  insufficient roles can return `403 workspace_permission_denied` before lookup. Enforce
  same-workspace lineage in PostgreSQL constraints/triggers, not only in Python.
- **Schema migrations:** Alpha's database is rebuildable only while it holds no real user
  accounts or manual uploads (leave alpha access requests unapproved). Once a real user
  exists, copy rows to `<table>_quarantine` before destructive revisions and ship
  `NOT NULL` backfills in the same revision. Add a new Alembic revision on head, stating in
  its docstring whether alpha needs a corpus reload; if two PRs create sibling revisions on
  the same parent, renumber one instead of adding a merge revision. Never edit
  `backend/alembic/baseline/`, merged revisions, or `alembic_version`. When retiring old
  per-revision migration tests after alpha runs them, keep the single-head, forward-upgrade,
  and ORM-model-match checks. Bump `DATA_GENERATION` (`backend/app/core/data_generation.py`)
  whenever a release cannot read data written by the previous release; bumping it causes
  `scripts/ops/deploy.sh` to refuse an in-place deploy so alpha runs a slot rebuild instead.
- **Scientific reproducibility:** Cite the published method or standard in
  `docs/scientific-methods.md` or `docs/statistical-methods.md` for any new or changed
  calculation and add `@pytest.mark.reference` test cases covering edge conventions.
  When a scientific regression baseline changes, bump the corresponding version constant so
  stored results become stale: `EVALUATOR_VERSION` (`services/scientific_methods.py`),
  `BALANCE_METHODS` versions (`services/balance/evaluator/methods.py`), `RESOLVER_VERSION`
  (`services/retained_execution.py`), or `BALANCE_RESOLVER_VERSION`
  (`services/balance/retained/resolve.py`). For Effects, bump `INDEPENDENT_MODEL_VERSION`
  or `STUDY_MODEL_VERSION` in `services/effects/fit/model.py` for each affected design family.

## Code conventions

- **Write paths:** Use `run_scoped_command` (`api/command_routes.py`) for workspace writes
  and `run_global_command` (`services/global_commands.py`) for
  platform/credential writes. Do not copy legacy `Depends(require_workspace_*)` handlers with a
  bare `db.commit()`. `make lint-session-commits` rejects unlisted `db.commit()` calls outside
  `backend/session-commit-allowlist.txt`.
- **Comments and docstrings:** Follow `.claude/skills/code-comments/SKILL.md`. Omit comments
  that describe what code does; explain only non-obvious constraints a reader would otherwise
  break. Write Google-style Python docstrings for non-obvious public APIs and scientific
  functions; omit restatement docstrings on obvious helpers.
- **UI copy:** Show a heading and controls. Omit subtitles, helper text, and descriptions
  unless they prevent a destructive mistake, a format/bound error, or confusion over a disabled
  control (marking exceptions with `eslint-disable-next-line` naming which of the three). Use
  `sr-only` for Radix dialog descriptions.
- **Exceptions:** Catch exceptions only to recover or translate for the caller; comment a blind
  `except` with its reason (`# noqa: BLE001` only where Ruff reports BLE001). Record which value
  failed and why in parsers.
- **Deletions:** Leave no compatibility shims, tombstone comments, docs describing removed code,
  or tests asserting deleted symbols are absent.
- **TypeScript:** Never use `any`. Match neighboring file naming conventions.
- **Tests:** Assert behavior through public APIs, database state, or rendered output—never
  assert constants against literals (`make lint-review-rules`), enum values, or generated SQL
  text. Keep completeness guards that fail when a new field lacks an owner. Put shared doubles
  and factories in `backend/tests/conftest.py` or existing helper modules.
- **Plans and commits:** Keep plans in `spec`-labeled GitHub issues or temporary branch files
  deleted before merge. Use atomic conventional commits (`type(scope): subject`).
- **Issues and cleanup:** Use `gh` for GitHub Issues (`needs-triage`, `needs-info`,
  `ready-for-agent`, `ready-for-human`, `wontfix`). Include one cleanup task from #659 in
  every batch of `ready-for-agent` lanes.
