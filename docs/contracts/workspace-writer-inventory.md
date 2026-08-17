# Workspace Writer Inventory

**Status:** Locked on 2026-07-17
**Schema boundary:** `docs/contracts/workspace-ownership.md`

This inventory assigns every current database writer to the PR that must supply
or derive workspace ownership before PR 6 makes owner columns non-null.
Reference-catalog writers are listed because they require platform-admin
authorization even though their rows stay global.

Paths in the tables are relative to `backend/`.

## HTTP Writers

| Source | Writes | Required change |
| --- | --- | --- |
| `app/api/endpoints/upload.py` | Uploaded file, run, source, ingestion job, raw/normalized/curated measurements, mapping | PR 5: resolve request workspace once and propagate an immutable snapshot through the pipeline |
| `app/api/endpoints/ingestion.py` | Reprocess job state and downstream ingestion rows | PR 5: derive workspace from the source; reject mixed/hidden source IDs |
| `app/api/endpoints/metric_mappings.py` | Mapping confirmation/remap and reprocessing | PR 5: derive from the source and enforce technician membership |
| `app/api/endpoints/runs.py` | Run events, phases, derived-metric recomputation | PR 5 for events/phases; PR 6 for materialization |
| `app/api/endpoints/samples.py` | Samples and assay results, optional curated measurement | PR 5: derive from run/sample context and validate all optional lineage |
| `app/api/endpoints/curation.py` | Curation ledger and curated measurement corrections | PR 5: bind action and reversal to the resolved workspace |
| `app/api/endpoints/analysis.py` | Analysis run/results and derived outputs | PR 6: bind analysis execution to a workspace and validate all input IDs |
| `app/api/endpoints/metrics.py` | Global metric definitions/revisions/review state | PR 3: platform-admin gate; PR 5 prevents private ingestion from auto-creating rows |
| `app/api/endpoints/units.py` | Global unit definitions | PR 3: platform-admin gate |
| `app/api/endpoints/settings.py` | Global system settings | PR 3: platform-admin gate |
| `app/api/endpoints/docs.py` | Generated schema documentation artifacts | No workspace owner; PR 3 platform-admin gate for build |

## Service and Worker Writers

| Source | Writes | Required change |
| --- | --- | --- |
| `app/services/ingestion_pipeline.py` | Jobs, mappings, raw/normalized/curated rows | PR 5: accept one immutable workspace ID; never infer from names |
| `app/workers/ingestion.py` | Job claim/retry state and pipeline execution | PR 5: claim the source workspace snapshot and preserve it across retry |
| `app/services/sample_writes.py` | Sample/assay persistence | PR 5: require a run-derived workspace |
| `app/services/correction_service.py` | Measurements and curation actions | PR 5: require workspace-scoped selections and reversal lineage |
| `app/services/curation/remap_handler.py` | Mapping updates and reprocessed measurements | PR 5: require the source workspace |
| `app/services/analysis_results.py` | Analysis run and results | PR 6: require workspace context and validate selected inputs |
| `app/services/derived_metrics.py` | Materialized derived metrics | PR 6: derive from run plus analysis lineage |
| `app/services/audit.py` | Append-only audit rows | PR 6: write hash-v2 rows with nullable global/workspace scope |
| `app/db/seeds/runner.py` | Global metric catalog | Remains platform-admin/operator-only; it never receives a workspace |

## Scripts and Operator Commands

| Source | Decision |
| --- | --- |
| `scripts/synth_data/load_corpus.py` | PR 5 requires an explicit workspace for legacy direct use; PR 9 replaces it with the resumable corpus ledger |
| `scripts/backfill_runs.py` | PR 5 requires an explicit operator workspace ID/slug and refuses omission |
| `scripts/backfill_temporal_boundaries.py` | PR 5 scopes its run selection to an explicit workspace |
| `scripts/convert_sample_time_to_datetime.py` | File-only converter; retained because it never reads or writes database state |
| `RunMetric` / `run_metrics` | No active writer; ownership inherits through immutable `run_id`, PR 4 scopes reads, and any future writer must derive the run from workspace context |
| `app/db/operator_database.py` | Read-only inventory/backup; no workspace mutation |
| `app/db/test_database.py` | Disposable test-database lifecycle; never points at a product database |
| Alembic migrations | Owner-role operator path; quarantine backfill is the only inference allowed |

Generated company-history files are not database writers. PR 9's bootstrap
command becomes the only supported full-corpus loader.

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
- PR 6 may make direct owners non-null only after every row above has dedicated
  positive and cross-workspace negative coverage.

## Delivery amendment (2026-07-24)

This amendment supersedes the future-tense framing of this inventory. Every
"Required change" cell above describes work that shipped in GitHub PRs #425–#436,
merged 2026-07-17. Read the PR column as a delivery record, not a plan.

The gating condition in "PR 6 may make direct owners non-null only after every row
above has dedicated positive and cross-workspace negative coverage" was satisfied;
`0010_enforce_workspace_ownership` is applied. PR 9's corpus bootstrap is now the
only supported full-corpus loader; `scripts/synth_data/load_corpus.py` remains only
for explicit-workspace legacy use.

The "Required Writer Rules" section stays in force for all new writers.

## Rolling baseline amendment (2026-08-17)

The inventory remains authoritative, but its migration references are delivery
history rather than active upgrade steps. All listed database constraints and writer
duties are installed by rolling baseline `pre_user_20260817_01`. Alembic remains an
owner-role construction path; there is no quarantine inference, repair, backfill, or
downgrade path in the current pre-user baseline. New writers must still satisfy every
rule above before the baseline is bumped.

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
