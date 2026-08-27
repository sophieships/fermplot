# Workspace Writer Inventory

**Status:** Locked on 2026-07-17
**Schema boundary:** `docs/contracts/workspace-ownership.md`

This inventory assigns every database writer the duty by which it supplies or
derives workspace ownership. Reference-catalog writers are listed because they
require platform-admin authorization even though their rows stay global.

Paths in the tables are relative to `backend/`.

## HTTP Writers

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/upload.py` | Uploaded file, run, source, ingestion job, raw/normalized/curated measurements, mapping | Resolve request workspace once and propagate an immutable snapshot through the pipeline |
| `app/api/endpoints/ingestion.py` | Reprocess job state and downstream ingestion rows | Derive workspace from the source; reject mixed/hidden source IDs |
| `app/api/endpoints/metric_mappings.py` | Mapping confirmation/remap and reprocessing | Derive from the source and enforce technician membership |
| `app/api/endpoints/runs.py` | Run events, phases, derived-metric recomputation, run rename, run archive | Derive the workspace from the run for events, phases, materialization, rename, and archive |
| `app/api/endpoints/samples.py` | Samples and assay results, optional curated measurement | Derive from run/sample context and validate all optional lineage |
| `app/api/endpoints/curation.py` | Curation ledger and curated measurement corrections | Bind action and reversal to the resolved workspace |
| `app/api/endpoints/analysis.py` | Analysis run/results and derived outputs | Bind analysis execution to a workspace and validate all input IDs |
| `app/api/endpoints/metrics.py` | Global metric definitions/revisions/review state | Platform-admin gate; private ingestion never auto-creates rows |
| `app/api/endpoints/units.py` | Global unit definitions | Platform-admin gate |
| `app/api/endpoints/settings.py` | Global system settings | Platform-admin gate |
| `app/api/endpoints/docs.py` | Generated schema documentation artifacts | No workspace owner; platform-admin gate for build |

## Service and Worker Writers

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/services/ingestion_pipeline.py` | Jobs, mappings, raw/normalized/curated rows | Accept one immutable workspace ID; never infer from names |
| `app/workers/ingestion.py` | Job claim/retry state and pipeline execution | Claim the source workspace snapshot and preserve it across retry |
| `app/services/sample_writes.py` | Sample/assay persistence | Require a run-derived workspace |
| `app/services/correction_service.py` | Measurements and curation actions | Require workspace-scoped selections and reversal lineage |
| `app/services/curation/remap_handler.py` | Mapping updates and reprocessed measurements | Require the source workspace |
| `app/services/analysis_results.py` | Analysis run and results | Require workspace context and validate selected inputs |
| `app/services/derived_metrics.py` | Materialized derived metrics | Derive from run plus analysis lineage |
| `app/services/audit.py` | Append-only audit rows | Write hash-v2 rows with nullable global/workspace scope |
| `app/db/seeds/runner.py` | Global metric catalog | Remains platform-admin/operator-only; it never receives a workspace |

## Scripts and Operator Commands

| Source | Decision |
| --- | --- |
| `app/db/corpus/loader.py` | Requires an explicit workspace for legacy direct use; the resumable corpus ledger bootstrap replaces it. Re-exported at `scripts/synth_data/load_corpus.py` |
| `app/db/load_demo_corpus.py` | Operator entrypoint for the corpus loader; resolves one explicit active workspace by slug or UUID and refuses any other status |
| `scripts/backfill_runs.py` | Requires an explicit operator workspace ID/slug and refuses omission |
| `scripts/backfill_temporal_boundaries.py` | Scopes its run selection to an explicit workspace |
| `scripts/convert_sample_time_to_datetime.py` | File-only converter; retained because it never reads or writes database state |
| `RunMetric` / `run_metrics` | No active writer; ownership inherits through immutable `run_id`, reads are workspace-scoped, and any future writer must derive the run from workspace context |
| `app/db/operator_database.py` | Read-only inventory/backup; no workspace mutation |
| `app/db/test_database.py` | Disposable test-database lifecycle; never points at a product database |
| Alembic migrations | Owner-role construction path; the pre-user baseline allows no quarantine inference, repair, backfill, or downgrade |

Generated company-history files are not database writers. The corpus bootstrap
command is the only supported full-corpus loader.

## Required Writer Rules

- Workspace ownership comes from resolved server context or an explicit local
  operator argument, never from a request-body owner, record name, CSV column,
  or synthetic-data heuristic.
- A writer may derive scope only through a database-enforced same-workspace
  parent relationship.
- Retryable work snapshots the workspace at job creation and does not
  re-resolve it under another principal.
- Mixed-workspace input IDs fail before any write and reveal no partial counts.
- Global catalog creation is never a side effect of ordinary workspace
  ingestion.
- Direct owners are non-null, and every row above carries dedicated positive
  and cross-workspace negative coverage. A new writer earns its place here the
  same way.

All constraints and duties here are installed by the frozen baseline
`pre_user_20260827_01`; see `docs/pre-v0-1-migration-policy.md`.

## Run rename and archive amendment (2026-08-17)

The `app/api/endpoints/runs.py` row above also covers two writers added in
GitHub issue #473: `PATCH /api/runs/{run_id}` (workspace scientist) renames a run,
edits its description, and sets any status except `archived` — which is also how an
archived run is restored — and `DELETE /api/runs/{run_id}` (workspace admin)
archives it by setting `status = 'archived'`.

Both satisfy the "Required Writer Rules" that stay in force. Ownership comes
only from the resolved request context: each writer loads the run through
`_get_scoped_run_or_404`, so a request body can never choose an owner and a run
in another workspace is a generic 404 taken before any write. Each mutation is
recorded through `app/services/audit.py` under `TargetType.RUN` with the owning
`workspace_id`, and the pair has positive plus cross-workspace negative coverage
in `backend/tests/test_workspace_write_scoping.py`.

Archiving is deliberately a soft delete recorded in the audit chain rather than a
hard delete or a curation-ledger action. `measurements.run_id` is
`ON DELETE RESTRICT`, so any run that carries measurements — every ingested run —
refuses the delete outright. A measurement-free run would delete, and would cascade
away its run events, phases, samples, assay results, data sources, derived metrics,
and `run_metrics` while nulling `analysis_runs.run_id` and `corpus_load_items.run_id`.
That last one is the provenance hazard: the delete releases the run's
`corpus_run_key`, so the corpus bootstrap silently re-creates the run as a new row and
the identity `uq_runs_workspace_corpus_run_key` exists to hold is lost. The curation ledger is the wrong
home for the same reason: `chk_curation_actions_action_type` constrains
`CurationAction.action_type` to seven measurement, mapping, and reversal actions,
none of them run-level, so a run entry would need a schema change and would add
nothing the hash-chained audit rows already provide.

## Identity writers amendment (2026-08-22)

Wave 1 of the sign-in run adds four sources that write identity rows, covering
five HTTP writers between them. They are recorded here rather than in the tables
above because the tables are a locked decision.

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/users.py` | User accounts, password hashes, platform role grants, workspace memberships | Platform-admin gate that does not wait for `WORKSPACE_ENFORCEMENT_ENABLED`; the workspace comes from an explicit `workspace_id` the admin names, never from context |
| `app/services/users.py` | The same rows; owns the SQL, not the transaction | Refuses a membership whose workspace does not exist, before any write |
| `app/api/endpoints/auth.py` | `users.password_hash`, on the sign-in that finds a superseded hash | Writes only the row the verified credential already identified |
| `app/db/bootstrap_admin.py` | One workspace, one admin account, one platform role grant, one active membership | Operator command; refuses to grant administrator access on a database that already holds accounts unless `--force-add`, and never rewrites an existing password |

The five HTTP writers are the platform-admin surface `POST /api/users`,
`PATCH /api/users/{user_id}` (which is also the administrative password set),
`POST /api/users/{user_id}/memberships`, and
`DELETE /api/users/{user_id}/memberships/{workspace_id}` — plus the
opportunistic password rehash on `POST /api/auth/login`.

How these sit with the "Required Writer Rules" that stay in force:

- **Ownership comes from resolved server context or an explicit operator
  argument.** A membership write is the second of those: a platform admin names
  the workspace, exactly as `scripts/backfill_runs.py` takes an explicit
  workspace and refuses omission. These writers create no product data, so there
  is no direct-owner column for a request body to choose.
- **Global catalog creation is never a side effect.** The role vocabulary is
  installed by the schema baseline (`alembic/baseline/structural_rows.sql`). None
  of these writers creates a role row; `bootstrap_admin` refuses and says the
  database was never migrated.
- **Revocation is deactivation.** `workspace_memberships.is_active` is what
  principal resolution filters on, so deactivating revokes access while keeping
  the grant history and the unique workspace/user slot. Deleting the row would
  discard both.

These writes are **not** recorded in the audit chain. `TargetType` has no `user`
or `workspace_membership` member and `audit_logs_target_type_check` constrains the
column, so auditing them needs a schema change. That is a gap worth closing, not
a decision that they should go unrecorded.
