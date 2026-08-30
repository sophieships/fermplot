# FermPlot Documentation Map

This directory is intentionally small.

## Current Docs

- `api-inventory.md` - Current API surface orientation and planned/unavailable frontend surfaces.
- `verification-commands.md` - Source-backed local and CI verification command matrix.
- `company-scale-synthetic-data.md` - Generated company-history demo corpus and loader.
- `workspace-demo-runbook.md` - Guarded local acceptance, demo rebuild, persona review,
  orphan recovery, and baseline rebuild.
- `v0-2-comparison-grid.md` - Overlay and small-multiples comparison views and their verification.
- `pre-v0-1-migration-policy.md` - Schema migration policy: the frozen baseline and the append-only revisions after it.
- `ops/deploy-production.md` - The deployment authority for `beta.fermplot.com`: topology,
  host prep, image publishing, first and routine deploys, TLS, rollback, backups, cost checklist.
- `ops/audit-partitions.md` - Audit partition maintenance: current shape and operational procedures.
- `performance/run-discovery-explain.md` - Measured query plans for run discovery at 1,000 runs.
- `performance/database-baseline.md` - Read-only database cost baseline, optional query
  profiling, and representative plan workflow.
- `performance/same-dataset-baseline.md` - Reproducible 12-run storage, API,
  ingestion, plan, connection, and provisional budget evidence.
- `performance/bounded-run-data.md` - Same-corpus bounded run-data and comparison
  timings, retained-row query plans, and plot-tier gate evidence.
- `contracts/metric-identity.md` - Locked metric identity, qualifier, versioning, and normalization decisions.
- `contracts/measurement-rw.md` - Locked measurement read/write, quality, curation, and comparison read-surface decisions.
- `contracts/run-data.md` - Run time-series response contract for sparse per-variable series.
- `contracts/run-comparison.md` - `POST /api/runs/compare` request/response contract and fixtures.
- `contracts/source-interpretation.md` - Locked source timestamp interpretation and run time-origin decisions.
- `contracts/ingestion-worker.md` - Locked ingestion lease, retry, replay, and asynchronous upload decisions.
- `contracts/workspace-ownership.md` - Locked workspace ownership and authorization boundary.
- `contracts/workspace-writer-inventory.md` - Per-writer workspace ownership duties for every database writer.

## Canonical Setup Docs

- `../README.md` - Project overview and full-stack quick start.
- `../frontend/README.md` - Frontend setup, commands, and current frontend surface.
- `../backend/README.md` - Backend setup, commands, database policy, and API examples.
- `../backend/docs/API.md` - Backend API documentation.
- `../backend/docs/DATABASE.md` - Database schema overview and the migration workflow.
- `../docker/README.md` - Local Docker operations (development and prod-like); points at `ops/deploy-production.md` for the deploy host.

When in doubt, prefer current source and `bash scripts/discover.sh` over historical notes.
