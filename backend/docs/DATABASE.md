# Database

PostgreSQL 16, SQLAlchemy 2 declarative models in `app/models/`, Alembic migrations in
`alembic/`. Sphinx autodoc (`docs/sphinx/`) renders the model docstrings.
`scripts/validate_model_docstrings.py` rejects class or module docstrings under 50 characters
in `app.models.base` and `app.models.domain`. See the unit test
`tests/test_validate_model_docstrings.py` and `make ci-backend-docs-validate`.
`.claude/skills/code-comments/SKILL.md` gives the docstring rules.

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
which restore the schema beta ran on 2026-08-27. This includes the audit partitions,
functions, triggers and column-list foreign keys SQLAlchemy cannot emit. Append a revision
for every later change. See `docs/pre-v0-1-migration-policy.md` for the policy.

Table groups, by name in `schema.sql`:

- Identity and access: `users`, `user_roles`, `roles`, `user_sessions`, `access_requests`,
  `service_principals`, `service_principal_roles`, `workspaces`, `workspace_memberships`.
- Runs: `experiments`, `runs`, `run_events`, `process_phases`.
- Sources and ingestion: `uploaded_files`, `data_sources`, `ingestion_jobs`,
  `corpus_loads`, `corpus_load_items`.
- Observations and curation include `measurements_raw`, which holds immutable parsed
  cells. `measurements_normalized` holds the resolved metric and unit, quality flags,
  and metric-version lineage. `measurements` serves curated reads. This group also
  includes `samples`, `assay_results`, and `curation_actions`, the record of corrections.
  `remap_metric` actions reprocess the affected data source.
- Metric catalog: `units`, `measurement_types` (with per-metric `quality_rules` JSONB),
  `metric_revisions`, `metric_hierarchies`, `metric_mappings`.
- Analysis: `analysis_runs`, `analysis_results`.
- Audit: `audit_logs` (partitioned); `system_settings`.

Workspace-owned tables carry a NOT NULL `workspace_id`. Composite foreign keys and
deferrable constraint triggers enforce same-workspace lineage (`docs/contracts/workspace-ownership.md`).

The read indexes on `measurements` are `idx_measurements_*` in `schema.sql` and later revisions.

- `(run_id, measurement_type_id, time_hours DESC)` supports run data and comparison.
- `(file_id, measurement_type_id, time_hours DESC)` supports file reads.
- `(run_id, quality) INCLUDE
(workspace_id)` supports per-run quality counts.
- `(normalized_measurement_id)` supports lineage joins.
- `(run_id, ts_utc)` (revision 0044) supports lookup of a run's latest absolute timestamp.

`measurements_raw` has indexes on `(data_source_id, column_name, row_index)` and
`(data_source_id, column_name, time_hours)`.

## Changing the schema

1. Edit the models.
2. Run `uv run alembic revision --autogenerate -m "..."` from `backend/`.
3. Read the revision file.
4. Trim the revision file.
5. Put functions, triggers and partitions in `op.execute`.
6. Include each new NOT NULL column's backfill in the same revision.
7. Run `uv run alembic upgrade head`.
8. Run `alembic check`, which must report no drift.
9. Run `make ci-integration` to replay the baseline through every revision on an empty database.
10. Rebuild the docs (`make html`) if a model docstring changed.
