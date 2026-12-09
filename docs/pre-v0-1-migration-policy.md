# Schema Migration Policy

The schema baseline froze on 2026-08-27. Migration history is append-only from it.

Alpha's database is rebuildable. It holds only what a reload recreates. A revision may drop
or rebuild data. Sophie then reloads alpha from the corpus. A reload recreates the following.

- **Sophie's accounts.**
- **The shared demo account** (`DEMO_USER_EMAIL`, `backend/app/core/demo_access.py`). It
  is a read-only viewer. It writes nothing and counts as Sophie's. Leave access requests on
  alpha unapproved. An approval creates an account outside Sophie's accounts.
- **Corpus data**: the synthetic corpus, and public datasets that the corpus loader
  rebuilds from a pinned source. A public dataset counts only when the loader reads it
  from a manifest entry. It also counts only when the loader stops on a failed fetch or a
  checksum mismatch.
  The entry names the deposit and its version, the file URL, the SHA-256, and the license
  (the fields of `backend/scripts/intake_public_set.jsonl`). A manual upload never counts,
  even if the file is public.

Work people add to corpus runs on alpha (corrections, events, notes, artifacts) is
disposable: a reload drops it.

## The frozen baseline

- `backend/alembic/versions/0001_pre_user_baseline.py`, revision `pre_user_20260827_01`,
  is the root of the history. It replays `backend/alembic/baseline/schema.sql`. That file
  is a `pg_dump --schema-only` of a database built at that revision. It also replays
  `backend/alembic/baseline/structural_rows.sql`, which supplies the rows every seed
  runner assumes.
  It reads nothing from the SQLAlchemy models, so a fresh database always starts from
  exactly the schema `beta.fermplot.com` ran when the baseline froze.
- Git tag `schema-baseline-pre_user_20260827_01` marks the freeze.
- `backend/tests/test_schema_baseline.py` pins the SHA-256 of both baseline files and
  requires a single linear history rooted at that revision. It upgrades the frozen
  baseline to head with the structural rows intact and runs `alembic check` at head.
- The baseline revision refuses a downgrade because it would drop every table. To reverse
  a migration, restore the copy that `deploy.sh` takes before the migration or restore
  from a backup.

## Rules

- **A schema change is a new revision file.** Edit the models first. Then run
  `uv run alembic revision --autogenerate -m "<what changed>"` from `backend/` and read
  and trim the generated file. `alembic/env.py` excludes objects that autogenerate
  cannot compare. These are the SQL-only audit partitions and `idx_runs_workspace_seed`,
  a CASE-expression index.

  Write changes to those objects by hand. `alembic check` does not catch those changes.

  Use `op.execute` for changes to functions, triggers, and partitions in the same revision.
- **A revision may drop or rebuild data.** Its docstring says what data the revision loses
  and whether alpha needs a corpus reload after deployment. Increase `DATA_GENERATION`
  (`backend/app/core/data_generation.py`) when a release cannot read data the previous
  release wrote. `scripts/ops/deploy.sh` then refuses an in-place deployment.
- **Never edit the baseline files or a merged revision.** The pinned hashes and the
  deployed `alembic_version` both assume every file matches the file that shipped. Fix
  a bad revision with another revision. The one exception is when two revisions with the
  same parent reach main.

  Make the one that no green main run has published a child of
  the other and renumber its file. A merge revision would break the linear history.
  A deployed database may already record a published revision.
- **Never rewrite `alembic_version` by hand on a deployed database.** If a database records
  a revision the checkout does not know, `alembic/env.py` invokes the history rule and
  refuses to migrate the database.
- **`make ci-integration` proves the forward upgrade.** It starts from an empty database.
  Each invocation replays the frozen baseline and every appended revision.
  `test_schema_baseline.py` also checks that the rows survive and `alembic check` passes
  at head. A revision that works only on a fresh `create_all` cannot pass.
- **Alpha ships schema changes through a slot rebuild.** Build the new slot from the demo
  corpus before switching traffic ([empty database bootstrap](ops/empty-database-bootstrap.md)).
  Alpha never runs Alembic downgrades. To undo a failed in-place migration, use
  `scripts/ops/undo-migration.sh` to swap in the database copy from before the migration.
- **Keep a revision's data test until alpha applies it.** The pull request that follows
  the alpha deployment or slot rebuild deletes that revision's upgrade, downgrade, and
  data move tests. Keep the checks that apply to every revision. These include the single
  head, the frozen baseline's forward upgrade, and the match between models and the head
  schema. Test current database rules in ordinary integration tests against head.

`make dev-db-rebuild` resets a disposable local development database and nothing else.
Reloading alpha is Sophie's action.

## Rules that return with the first real user

The first account or dataset outside the list at the top of this page ends alpha. At that
point, squash the migration history into a new baseline (#200). The rules in this section
apply to every revision merged from then on and replace the alpha rules for rebuildable data
and migration test retirement.

- **Existing rows stay valid.** A new NOT NULL column ships with its backfill in the same
  revision (add nullable → `UPDATE` → `ALTER ... SET NOT NULL`). No revision may depend on a
  rebuild.
- **Destructive revisions quarantine before they delete.** Observation rows include
  `measurements`, `measurements_normalized`, `measurements_raw`, audit rows, and anything
  a scientist could later ask about. Before a revision deletes or overwrites those rows,
  it copies them to `<table>_quarantine` with the revision ID and a reason. The same
  revision logs the count. A column replacement that holds every old value does not
  count as a deletion. The revision's docstring explains why the change is lossless
  (`0009_exact_unit_conversion_ratios.py` is the model).

  Revision `0006_no_infinite_measurements.py` deleted rows without a quarantine copy.
  This rule exists because those rows are gone (#690). Write the shared quarantine helper
  under `alembic/` with the first revision that needs it.

### Repairs and rollback

Required data backfills stay with the schema change that depends on them, as the
existing-rows rule requires. A repeatable maintenance operation can be an operator
command when an actual operational need exists; it is not a reason to relocate a merged
migration. Adding a
later revision cannot prevent an earlier repair from executing during a forward upgrade.

For new migrations, describe what a downgrade can preserve. Reversing a schema change
must not silently discard retained evidence or restore a representation that cannot hold
the existing rows. Refuse that reversal when it is unsafe and use the coherent backup
and matching released images described in the deployment procedure. A data repair that
cannot reconstruct the original values keeps the corrected values. Never invent old
values or decrease monotonic data revisions merely to make a downgrade symmetrical.
Test the specific preservation or refusal behavior rather than imposing one historical
downgrade implementation on every kind of change.

The existing sample-time repair remains in its revision. When fermPlot knows the run's
time origin, sample creation projects elapsed hours. Without the origin, sample creation
preserves missing hours. The migration repairs older timestamp-only rows once. There is
no demonstrated recurring repair requirement in that path, so this cleanup adds neither
an operator command nor a new database revision. A future operational defect requires its
own evidence and scope.
