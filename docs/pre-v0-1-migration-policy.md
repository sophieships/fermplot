# Schema Migration Policy

The schema baseline froze on 2026-08-27. Migration history is append-only from it.

## The frozen baseline

- `backend/alembic/versions/0001_pre_user_baseline.py`, revision `pre_user_20260827_01`,
  is the root of the history. It replays `backend/alembic/baseline/schema.sql` (a
  `pg_dump --schema-only` of a database built at that revision) and
  `backend/alembic/baseline/structural_rows.sql` (the rows every seed runner assumes).
  It reads nothing from the SQLAlchemy models, so a fresh database always starts from
  exactly the schema beta was running when the baseline froze.
- Git tag `schema-baseline-pre_user_20260827_01` marks the freeze.
- `backend/tests/test_schema_baseline.py` pins the SHA-256 of both baseline files, requires
  a single linear history rooted at that revision, upgrades the frozen baseline to head
  with the structural rows intact, and runs `alembic check` at head.
- Downgrading the baseline is refused: it would drop every table. Reversal of anything
  is a backup restore.

## Rules from here on

1. **A schema change is a new revision file.** From `backend/`:
   `uv run alembic revision --autogenerate -m "<what changed>"` after editing the models,
   then read and trim the generated file. `alembic/env.py` hides from autogenerate the
   objects it cannot compare — the audit partitions and chain head (SQL-only) and
   `idx_runs_workspace_seed` (a CASE-expression index) — so a change to one of those
   is written by hand and is not caught by `alembic check`.
   Functions, triggers, and partitions change with `op.execute` in the same revision.
2. **Existing rows stay valid.** A new NOT NULL column ships with its backfill in the same
   revision (add nullable → `UPDATE` → `ALTER ... SET NOT NULL`). Nothing depends on a
   rebuild any more.
3. **Never edit the baseline files or a merged revision.** The pinned hashes and the
   deployed `alembic_version` both assume every file is exactly what shipped. Fix a bad
   revision with another revision.
4. **Never rewrite `alembic_version` by hand on a durable database.** A database stamped
   with a revision the checkout does not know is refused by `alembic/env.py` with the
   history rule, not migrated.
5. **`make ci-integration` is the forward-upgrade proof.** It starts from an empty
   database, so every run replays the frozen baseline through every appended revision;
   `test_schema_baseline.py` additionally asserts the rows survive and `alembic check`
   is clean at head. A revision that only works on a fresh `create_all` cannot pass.
6. **Deploys migrate in place.** The backend entrypoint's `alembic upgrade head` applies
   appended revisions to beta's existing data during `docker compose up`. Take a backup
   first (`docs/ops/deploy-production.md`, section (i)).

`make dev-db-rebuild` remains the way to reset a disposable local development database;
it is never the answer for beta or any database holding accounts.

## Before the freeze

Until 2026-08-27 the repository carried one mutable "rolling" revision that was
re-rendered from the models on every schema change, and any database at an older
revision id was rebuilt rather than migrated. That epoch ended when beta acquired
real accounts; its last revision id is the frozen baseline above.
