# Pre-v0.1 Migration Policy

Last reviewed: 2026-05-13.

FermPlot used pre-v0.1 schema iteration rules while the product had no user-facing
v0.1 release, external users, or irreplaceable staging data. Under that policy,
the migration history could be squashed into a fresh baseline when the schema was
still being learned and all local data could be regenerated.

That allowance has now been used for the v0.1 schema baseline in
`backend/alembic/versions/0001_v0_1_schema_baseline.py`.

## Rules Before The v0.1 Tag

- SQLAlchemy models remain the current schema source of truth.
- Alembic remains the empty-database setup path.
- Disposable local databases may be reset, seeded, and reingested.
- Data-preserving migrations are required only for state that cannot be
  regenerated, such as durable uploaded source files, curated mappings, manual
  quality flags, identity data, or audit records.
- The v0.1 baseline represents the committed schema for new installs.

## Rules After v0.1

After the v0.1 tag, or as soon as external users depend on persisted data, use
append-only migrations with explicit backfills and compatibility review for every
schema change. Do not squash or rewrite migration history for deployed databases.
