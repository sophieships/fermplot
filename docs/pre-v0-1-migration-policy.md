# Pre-user Schema Policy

FermPlot has no external users or irreplaceable database environment. The database
therefore uses one mutable rolling baseline so schema design can change without
maintaining compatibility code for disposable local states.

## Current epoch

- `backend/alembic/versions/0001_pre_user_baseline.py` is the only revision file.
- SQLAlchemy models own ordinary tables, columns, constraints, and indexes.
- `backend/app/db/current_schema/` owns the narrow PostgreSQL-specific surface.
- Every schema change updates the baseline and bumps its revision ID.
- A stale revision is an intentional hard failure that directs the developer to
  `make dev-db-rebuild`.
- Downgrade is unsupported. Mutable metric catalogs and development/demo data remain
  in idempotent seed and corpus loaders rather than the schema baseline.

The guarded rebuild is allowed only for the explicit local development targets and
requires development mode, workspace enforcement, and matching application/owner
DSNs. Test databases use their separate explicit disposable lane.

## Onboarding freeze

Before the first external tester or irreplaceable database exists:

1. freeze and tag the current baseline;
2. make the initial revision self-contained and immutable;
3. switch project guidance to append-only migrations;
4. require data-preserving backfills and forward-upgrade tests from the last deployed
   revision; and
5. never rewrite migration history for an environment that may contain durable data.
