# FermPlot Documentation Map

Last reviewed: 2026-05-13.

This directory is intentionally small. Older planning docs were removed because they described repo states that no longer exist and were causing agents to work from stale assumptions.

## Current Docs

- `api-inventory.md` - Current API surface orientation and planned/unavailable frontend surfaces.
- `verification-commands.md` - Source-backed local and CI verification command matrix.
- `company-scale-synthetic-data.md` - Generated company-history demo corpus and loader.
- `workspace-demo-runbook.md` - Guarded local acceptance, demo rebuild, persona review,
  recovery, and downgrade procedures.
- `workspace-demo-data-implementation-plan.md` - PR-by-PR plan for workspace isolation,
  development personas, company-scale demo data, and essential acceptance coverage.
- `pre-v0-1-migration-policy.md` - Record of the pre-v0.1 migration squash allowance.
- `v0-1-release-readiness.md` - v0.1 schema baseline, release checklist, and happy path.
- `contracts/metric-identity.md` - Locked metric identity, qualifier, versioning, and normalization decisions.
- `contracts/measurement-rw.md` - Locked measurement read/write, quality, curation, and comparison read-surface decisions.
- `contracts/run-data.md` - Run time-series response contract for sparse per-variable series.

## Canonical Setup Docs

- `../README.md` - Project overview and full-stack quick start.
- `../frontend/README.md` - Frontend setup, commands, and current frontend surface.
- `../backend/README.md` - Backend setup, commands, database policy, and API examples.
- `../backend/docs/API.md` - Backend API documentation.
- `../backend/docs/DATABASE.md` - Database schema overview and v0.1 migration baseline.
- `../docker/README.md` - Docker operations.

When in doubt, prefer current source and `bash scripts/discover.sh` over historical notes.
