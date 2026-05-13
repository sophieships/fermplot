# v0.1 Release Readiness

Last reviewed: 2026-05-13.

## Schema Baseline

- Baseline revision: `0001_v0_1`
- Migration file: `backend/alembic/versions/0001_v0_1_schema_baseline.py`
- Previous Wave 1-4 migration history was squashed under the pre-v0.1 policy.
- Fresh installs should run `cd backend && uv run alembic upgrade head`.
- Existing pre-v0.1 local databases should be treated as disposable: reset to base,
  upgrade to head, reseed, and reingest source files as needed.

## Release Checklist

- [ ] Fresh database builds with `uv run alembic upgrade head`.
- [ ] `uv run python -m app.db.seeds.runner metrics --dry-run` can inspect common metric seeds.
- [ ] Backend tests pass.
- [ ] Frontend tests, typecheck, and build pass.
- [ ] `bash scripts/discover.sh` agrees with `docs/api-inventory.md`.
- [ ] Upload -> ingest -> review -> curate -> analyze -> compare happy path is smoke-tested.
- [ ] Remote CI status is recorded, but local verification plus review is the development gate for this queue.

## Core Happy Path

1. Upload a CSV through `POST /api/upload`; the backend stores the durable source
   file, creates or attaches a run, creates a data source, and queues/executes
   ingestion.
2. Ingestion writes immutable `MeasurementRaw` rows, resolves metric mappings,
   writes normalized measurements, validates quality, and materializes curated
   `Measurement` rows as the public read surface.
3. Review metric mappings through `/api/runs/{run_id}/metric-mappings` or
   `/api/data-sources/{data_source_id}/metric-mappings`; confirmed mappings are
   preserved by reprocess.
4. Curate measurements through `/api/curation/*`; corrections flow through
   `CorrectionService`/`CurationAction` and write audit entries.
5. Analyze persisted file or run data through `/api/analyze/{file_id}` or
   `/api/analysis-runs`; analysis warnings use the canonical structured shape.
6. Compare runs through `POST /api/runs/compare`; the sparse comparison contract
   reads curated measurements and preserves per-series time/value sparsity.

## Local URLs

- Frontend: `http://localhost:3100`
- Docker backend API: `http://localhost:8100`
- Direct uvicorn backend: `http://localhost:8000`

For Docker development, `.env` must leave `DATABASE_URL` unset or point it at
Postgres. A stale SQLite override such as `sqlite:///./data/fermplot.db` will
start the backend against the wrong database while migrations run against
Postgres.
