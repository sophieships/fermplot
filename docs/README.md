# FermPlot Documentation Map

This directory is intentionally small. Older planning docs were removed because they described repo states that no longer exist and were causing agents to work from stale assumptions.

## Current Docs

- `api-inventory.md` - Current API surface orientation and planned/unavailable frontend surfaces.
- `verification-commands.md` - Source-backed local and CI verification command matrix.
- `company-scale-synthetic-data.md` - Generated company-history demo corpus and loader.
- `workspace-demo-runbook.md` - Guarded local acceptance, demo rebuild, persona review,
  recovery, and downgrade procedures.
- `pre-v0-1-migration-policy.md` - Record of the pre-v0.1 migration squash allowance.
- `ops/audit-partitions.md` - Audit partition maintenance: current shape and operational procedures.
- `performance/run-discovery-explain.md` - Measured query plans for run discovery at 1,000 runs.
- `contracts/metric-identity.md` - Locked metric identity, qualifier, versioning, and normalization decisions.
- `contracts/measurement-rw.md` - Locked measurement read/write, quality, curation, and comparison read-surface decisions.
- `contracts/run-data.md` - Run time-series response contract for sparse per-variable series.
- `contracts/run-comparison.md` - `POST /api/runs/compare` request/response contract and fixtures.
- `contracts/workspace-ownership.md` - Locked workspace ownership and authorization boundary.
- `contracts/workspace-writer-inventory.md` - Per-writer workspace ownership duties for every database writer.

## Canonical Setup Docs

- `../README.md` - Project overview and full-stack quick start.
- `../frontend/README.md` - Frontend setup, commands, and current frontend surface.
- `../backend/README.md` - Backend setup, commands, database policy, and API examples.
- `../backend/docs/API.md` - Backend API documentation.
- `../backend/docs/DATABASE.md` - Database schema overview and v0.1 migration baseline.
- `../docker/README.md` - Docker operations.

When in doubt, prefer current source and `bash scripts/discover.sh` over historical notes.
