# Schema Migration Policy

The schema baseline froze on 2026-08-27. Migration history is append-only from it.

Alpha's database is rebuildable. It holds only what a reload makes again, so a revision may
drop or rebuild data, and alpha is reloaded from the corpus afterwards. That is:

- **Sophie's accounts.**
- **The shared demo account** (`DEMO_USER_EMAIL`, `backend/app/core/demo_access.py`). It
  is a read-only viewer, writes nothing, and counts as Sophie's. Access requests on alpha
  stay unapproved, because approving one creates an account that is not Sophie's.
- **Corpus data**: the synthetic corpus, and public datasets that the corpus loader
  rebuilds from a pinned source. A public dataset counts only when the loader reads it
  from a manifest entry that names the deposit and its version, the file URL, the
  SHA-256 and the licence (the fields of `backend/scripts/intake_public_set.jsonl`), and
  stops when the file cannot be fetched or its checksum differs. A file uploaded by hand
  never counts, even a public one.

Work people add to corpus runs on alpha (corrections, events, notes, artifacts) is
disposable: a reload drops it.

## The frozen baseline

- `backend/alembic/versions/0001_pre_user_baseline.py`, revision `pre_user_20260827_01`,
  is the root of the history. It replays `backend/alembic/baseline/schema.sql` (a
  `pg_dump --schema-only` of a database built at that revision) and
  `backend/alembic/baseline/structural_rows.sql` (the rows every seed runner assumes).
  It reads nothing from the SQLAlchemy models, so a fresh database always starts from
  exactly the schema `beta.fermplot.com` ran when the baseline froze.
- Git tag `schema-baseline-pre_user_20260827_01` marks the freeze.
- `backend/tests/test_schema_baseline.py` pins the SHA-256 of both baseline files, requires
  a single linear history rooted at that revision, upgrades the frozen baseline to head
  with the structural rows intact, and runs `alembic check` at head.
- Downgrading the baseline is refused: it would drop every table. Reversal is the copy
  `deploy.sh` takes before a migration, or a backup restore.

## Rules

1. **A schema change is a new revision file.** From `backend/`:
   `uv run alembic revision --autogenerate -m "<what changed>"` after editing the models,
   then read and trim the generated file. `alembic/env.py` hides from autogenerate the
   objects it cannot compare — the audit partitions (SQL-only) and
   `idx_runs_workspace_seed` (a CASE-expression index) — so a change to one of those
   is written by hand and is not caught by `alembic check`.
   Functions, triggers, and partitions change with `op.execute` in the same revision.
2. **A revision may drop or rebuild data.** Its docstring says what is lost and whether
   alpha needs a corpus reload after the deploy.
   Bump `DATA_GENERATION` (`backend/app/core/data_generation.py`) when a release cannot read
   data the previous release wrote. `scripts/ops/deploy.sh` then refuses an in-place deploy.
3. **Never edit the baseline files or a merged revision.** The pinned hashes and the
   deployed `alembic_version` both assume every file is exactly what shipped. Fix a bad
   revision with another revision. The one exception is two revisions on one parent that
   both reach main. Re-point the one that no green main run has published onto the other
   and renumber its file. A merge revision would break the single line, and a published
   revision may already stamp a deployed database.
4. **Never rewrite `alembic_version` by hand on a deployed database.** A database stamped
   with a revision the checkout does not know is refused by `alembic/env.py` with the
   history rule, not migrated.
5. **`make ci-integration` proves the forward upgrade.** It starts from an empty
   database, so every run replays the frozen baseline through every appended revision;
   `test_schema_baseline.py` additionally asserts the rows survive and `alembic check`
   is clean at head. A revision that only works on a fresh `create_all` cannot pass.
6. **Alpha ships schema changes through a slot rebuild.** Build the new slot from the demo
   corpus before switching traffic ([empty database bootstrap](ops/empty-database-bootstrap.md)).
   Alpha never runs Alembic downgrades. To undo a failed in-place migration, use
   `scripts/ops/undo-migration.sh` to swap in the database copy taken before the migration.
7. **Keep a revision's data test until alpha applies it.** The pull request that follows
   the alpha deploy or slot rebuild deletes that revision's upgrade, downgrade and data
   move tests. Keep the checks that apply to every revision, including the single head,
   the frozen baseline's forward upgrade and the match between the models and the head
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
- **Destructive revisions quarantine before they delete.** A revision that deletes or
  overwrites observation rows (`measurements`, `measurements_normalized`,
  `measurements_raw`, audit rows, anything a scientist could later ask about) first copies
  the affected rows to `<table>_quarantine` with the revision id and a reason, in the same
  revision, and logs the count. Replacing a column with a representation that holds every
  value the old one held is not a deletion; the revision's docstring says why the change
  is lossless (`0009_exact_unit_conversion_ratios.py` is the model). Revision
  `0006_no_infinite_measurements.py` deleted rows without a quarantine copy; those rows are
  gone, and this rule exists because of it (#690). The shared quarantine helper under
  `alembic/` is written with the first revision that needs it, not speculatively before.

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
cannot reconstruct the original values keeps the corrected values; it does not invent
old values or decrease monotonic data revisions merely to make downgrade symmetrical.
Test the specific preservation or refusal behavior rather than imposing one historical
downgrade implementation on every kind of change.

The existing sample-time repair remains revision-local. Current sample creation projects
elapsed hours when the run's origin is known and preserves missing hours when it is not;
the migration repairs older timestamp-only rows once. There is no demonstrated recurring
repair requirement in that path, so this cleanup adds neither an operator command nor a
new database revision. A future operational defect requires its own evidence and scope.
