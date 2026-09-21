# fermPlot — Agent Guide

Claude Code loads this file through the `@AGENTS.md` import in `CLAUDE.md`; edit this
file, never `CLAUDE.md`. It holds only what the code, the Makefile and `docs/` do not
already say. Where it disagrees with the source, the source is right and this file
needs fixing.

## Gates

- Run Makefile targets, not the commands they wrap; `make help` lists them.
  `make test-changed BASE_REF=origin/main` is the inner loop,
  `make ci-changed BASE_REF=origin/main` the branch gate and `make ci` the merge gate.
  `make ci` needs the compose database (`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`);
  `make ci-fast` needs no services.
- The test and CI targets run against guarded, disposable test databases. Run and
  rerun them without asking.
- Hosted CI bills every job and starts on `ready_for_review`. Keep a PR draft while
  iterating, run `make ci` once before the final push, then mark it ready. When
  the hosted run never starts, `make ci-attest` runs `make ci` on the clean, pushed head
  and posts `CI success` for it; it refuses once any hosted job has started, so it is
  never a way past a slow or red run.
- `make ci-scale` is not part of `make ci`. Run it before a release and after changing
  ingestion, corpus loading, reset or measurement lineage.

## Invariants

`docs/contracts/` holds the locked decisions. Read the relevant contract before work on
metrics, quality, curation, comparison or workspace ownership.

- Changing what a contract requires is an appended, dated section; an original decision
  is never edited. Delivery framing (future tense, PR numbers, revision IDs) is
  rewritten in place to describe the delivered system.
- Workspaces own private product data; metrics, units, roles and settings are global.
  `X-Workspace-ID` is the only workspace selector, and a request body never chooses an
  owner.
- A workspace or object the caller cannot see is a generic `404`, so existence never
  leaks. `403 workspace_permission_denied` is only for an object the caller can see.
- Same-workspace lineage is enforced in the database. App-level checks improve
  messages and are never the only enforcement.
- Beta holds real accounts. A schema change is a new Alembic revision on the current
  head that keeps existing rows valid. Never edit `backend/alembic/baseline/`, a merged
  revision, or `alembic_version` on a durable database
  (`docs/pre-v0-1-migration-policy.md`).
- `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` are both required and never
  fall back to `DATABASE_URL`; the Makefile defaults both to the compose test database.
  Never point them at a development or product database. `make test-db-prune` with
  `--all-test-databases --yes` also drops the bases other worktrees are using.

## Code

- Comments: as close to none as possible. A comment never says what the code does. It
  exists only where the code makes an unusual choice a competent reader would
  otherwise "fix", and it says why. Python docstrings are required by ruff;
  `.claude/skills/code-comments/SKILL.md` covers both.
- UI copy: a heading and the controls. No subtitles, helper text or descriptions under
  headings, cards, dialogs, fields or empty states, unless the text prevents a mistake
  (destructive consequence, format or bound, why a control is disabled). Dialog
  descriptions required by Radix are `sr-only`.
- Removed means gone: no shims, no comment or doc describing deleted code, no test that
  asserts a name or string from deleted code is absent.
- Catch an exception only where the code recovers from it or translates it for the
  caller; ruff rejects a blind `except` without a `noqa: BLE001 - reason`. A parser that
  rejects a value records which value and why, as `services/screening_csv.py` does.
- Tests assert behaviour through the public API, the database or rendered output. Do not
  assert constants, enum values, model field lists or generated SQL text. Put shared
  doubles and factories in `backend/tests/conftest.py` or an existing helper module.
- TypeScript: no `any`, Zod-validate external data, Server Components by default. Name
  files the way their neighbours are named.
- Plans and specs live in a GitHub issue labelled `spec`, or in a file on the feature
  branch that the last commit before merge deletes. `main` holds no plans; a delivered
  decision is recorded in the contract or guide it produced.
- Commits: conventional (`type(scope): subject`, imperative, short) and atomic, one
  logical change per commit.
