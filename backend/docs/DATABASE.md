# Database

PostgreSQL 16, SQLAlchemy 2 declarative models in `app/models/`, Alembic migrations in
`alembic/`. The model docstrings are rendered by Sphinx autodoc (`docs/sphinx/`), and
`scripts/validate_model_docstrings.py` (the unit test
`tests/test_validate_model_docstrings.py`, `make ci-backend-docs-validate`) rejects a class or module docstring under 50 characters in
`app.models.base` and `app.models.domain`. Docstring rules: `.claude/skills/code-comments/SKILL.md`.

## Building the docs

```bash
cd backend/docs/sphinx
make html                 # generates _static/schema-diagram.svg (eralchemy2), then sphinx-build
open _build/html/index.html
```

The schema diagram is a zoomable SVG; its generator rejects output above 2 MiB.
CI retains documentation previews for seven days on pull requests and 30 days on
main. Scientific regression and other CI evidence keep their separate retention.

The running backend serves the live schema at `GET /api/docs/schema` and
`GET /api/docs/schema/tables`.

## Schema

The frozen baseline `backend/alembic/versions/0001_pre_user_baseline.py` (revision
`pre_user_20260827_01`) replays `alembic/baseline/schema.sql` and `structural_rows.sql`,
the schema beta was running on 2026-08-27 including the audit partitions, functions,
triggers and column-list foreign keys SQLAlchemy cannot emit. Every later change is an
appended revision. Policy: `docs/pre-v0-1-migration-policy.md`.

Table groups, by name in `schema.sql`:

- Identity and access: `users`, `user_roles`, `roles`, `user_sessions`, `access_requests`,
  `service_principals`, `service_principal_roles`, `workspaces`, `workspace_memberships`.
- Runs: `experiments`, `runs`, `run_events`, `process_phases`, `run_metrics`.
- Sources and ingestion: `uploaded_files`, `data_sources`, `ingestion_jobs`,
  `corpus_loads`, `corpus_load_items`.
- Measurements: `measurements_raw` (immutable parsed cells), `measurements_normalized`
  (resolved metric and unit, quality flags, metric-version lineage), `measurements`
  (curated read surface), `samples`, `assay_results`, `curation_actions` (the correction
  ledger; `remap_metric` actions reprocess the affected data source).
- Metric catalog: `units`, `measurement_types` (with per-metric `quality_rules` JSONB),
  `metric_revisions`, `metric_hierarchies`, `metric_mappings`.
- Analysis: `analysis_runs`, `analysis_results`, `derived_metrics` (append-only run-scoped
  materialisations with a lineage hash; version allocation is serialised per key).
- Audit: `audit_logs` (partitioned), `audit_chain_head`; `system_settings`.

Workspace-owned tables carry a NOT NULL `workspace_id`; same-workspace lineage is enforced
by composite foreign keys and deferrable constraint triggers (`docs/contracts/workspace-ownership.md`).

Read-path indexes on `measurements` (`idx_measurements_*` in `schema.sql` and later revisions):
`(run_id, measurement_type_id, time_hours DESC)` for run data and comparison,
`(file_id, measurement_type_id, time_hours DESC)` for file reads, `(run_id, quality) INCLUDE
(workspace_id)` for per-run quality counts, `(normalized_measurement_id)` for lineage
joins, `(run_id, ts_utc)` (revision 0044) for a run's latest absolute timestamp. On
`measurements_raw`: `(data_source_id, column_name, row_index)` and
`(data_source_id, column_name, time_hours)`.

## Changing the schema

1. Edit the models, then `uv run alembic revision --autogenerate -m "..."` from `backend/`
   and read and trim the file. Functions, triggers and partitions go in `op.execute`.
2. A new NOT NULL column ships with its backfill in the same revision.
3. `uv run alembic upgrade head`, then `alembic check` must report no drift.
4. `make ci-integration` replays the baseline through every revision on an empty database.
5. Rebuild the docs (`make html`) if a model docstring changed.
