# Metric catalog

The bioprocess metric catalog (`measurement_types`) is global reference data, identical
in every environment. Ingestion resolves every CSV column against it. An empty catalog
is a fault. `MetricResolver` matches nothing. Normalization skips every parsed row and
curation writes nothing. Then `POST /api/runs/compare` returns `series: []`.

The container seeds the catalog on every start before the readiness probe. It uses
`MIGRATION_DATABASE_URL` when the operator sets it. The seed inserts only the seeded metrics
that are missing and never changes an existing one. `app.db.workspace_readiness` refuses
to boot on an empty catalog and prints the row count. The steps below are the recovery
path for a database that took uploads against an empty catalog.

Every command runs from the deploy directory on the box. Once per shell:

```bash
ssh fermplot-alpha
cd /srv/fermplot/deploy
alias dcp='docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml'
```

## 1. Verify

```bash
# Catalog size. 0 is the fault; a healthy catalog has ~30 rows.
dcp exec -T backend python -c \
  "from app.db.database import engine;from sqlalchemy import text;print(engine.connect().execute(text('SELECT count(*) FROM measurement_types')).scalar_one())"

# Ingestion outcome across the workspace. rows_normalized = 0 with rows_parsed > 0
# is the same fault seen from the other end.
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT status, count(*) FROM ingestion_jobs GROUP BY status;
   SELECT count(*) AS normalized FROM measurements_normalized;
   SELECT count(*) AS curated FROM measurements;
   SELECT count(*) FILTER (WHERE measurement_type_id IS NULL) AS unmapped, count(*) AS mappings FROM metric_mappings;"
```

The startup log carries the same numbers:

```bash
dcp logs backend | grep -E 'metric catalog|Metric catalog'
```

## 2. Seed the catalog

The seed inserts the missing metrics and leaves existing ones unchanged; safe to re-run. `fermplot_app` holds write privileges on
`measurement_types` once `REPAIR_APP_DB_ROLE=1` has run, but seed through the owner DSN
so the command does not depend on that repair:

```bash
dcp exec -T -e DATABASE_URL="$MIGRATION_DATABASE_URL" backend \
  python -m app.db.seeds.runner metrics
```

Without an owner DSN in the environment, the plain form uses the runtime DSN:

```bash
dcp exec -T backend python -m app.db.seeds.runner metrics
```

Re-verify with the count from step 1.

## 3. Re-ingest the uploads that produced nothing

The uploaded CSVs are still on the `uploads` volume. To recover the data, rerun the
pipeline. Preview first:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace alpha-studies --dry-run
```

The preview lists every time-series source in that workspace with no
`measurement_channels` rows. It excludes assay sources (see the ingestion-worker
contract). Drop `--dry-run` to write:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace alpha-studies
```

The command commits each source separately and reports its curated row count on one
line. One unreadable source does not discard the rest. The command finds nothing on
a second run. It refuses to run while the catalog is empty. Repeat for any other workspace
(`--workspace default`).

Re-running the pipeline also refreshes `run_start_ts_utc` / `run_end_ts_utc`, so the
Start and End columns on the run list populate.

For a single source with an operator signed in, the HTTP route does the same:

```
POST /api/ingestions/{data_source_id}/reprocess
  Authorization: Bearer <session access token> (or a session cookie)
  X-Workspace-ID: ...       (workspace technician or above)
```

## 4. Confirm the recovery

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(*) AS curated FROM measurements;
   SELECT status, count(*) FROM ingestion_jobs GROUP BY status;
   SELECT count(*) FILTER (WHERE run_start_ts_utc IS NULL) AS runs_without_bounds FROM runs;
   SELECT status, count(*) FROM uploaded_files GROUP BY status;"
```

`measurements` must be non-zero, `ingestion_jobs` must hold no `failed` rows for the
recovered sources, and `runs_without_bounds` must be 0. Then open `/analytics/compare`,
pick two runs and Relative time: the chart draws. An upload that maps no column
finishes `failed` with the reason on the job, the upload row, and the Data Library.
