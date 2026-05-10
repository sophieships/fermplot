# FermPlot v0.1 Core Data Trust Plan

Last verified: 2026-05-10 against `main` at commit `03ba374`.

This plan is the durable source for the `v0.1-core-data-trust` GitHub issue queue
and long-running `/goal` dispatcher sessions. Keep `/goal` short; put scope,
dependencies, acceptance criteria, and verification evidence in GitHub issues.

## Verification Summary

I verified the attached planning draft against the repository rather than treating
it as authoritative.

Confirmed source of truth:

- `README.md` describes the current product surface: upload/ingestion, run views,
  metric library, normalized reads, file-level analysis, audit/auth foundations,
  and some placeholder areas.
- `docs/api-inventory.md` lists implemented API route families. Current routes
  include upload, file data, normalized data, runs, run comparison, run events,
  ingestion jobs/reprocess, metrics, audit, auth, settings, units, and docs.
- `docs/contracts/measurement-rw.md` is locked and says public run detail,
  comparison, bulk data, export, and analysis input should read curated
  `Measurement`; normalized rows are for quality review and rules debugging.
- `docs/contracts/metric-identity.md` is locked and says canonical metric identity
  is mutable `MeasurementType` plus `MetricRevision`, with stable public code and
  qualifier-aware semantics.
- `docs/contracts/run-data.md` is locked and says run data is sparse per variable:
  `unified_time` is the union, while each variable has its own paired `times` and
  `values`.
- `review/PR_REVIEW_WORKFLOW.md` already exists and describes the repo's review
  artifact format. Goal agents should also dispatch an Opus PR review loop.

Verified current implementation:

- Present: `Measurement`, `MeasurementRaw`, `MeasurementNormalized`,
  `MeasurementType`, `MetricRevision`, `MetricMapping`, `Run`, `RunEvent`,
  `DataSource`, `IngestionJob`, `AuditLog`, and `RunMetric`.
- Present: staged ingestion pipeline with parse, normalize, validate, curate, and
  data-source reprocess behavior.
- Present: metric resolver, unit normalization, quality vocabulary enforcement,
  audit logging, and backend-backed comparison chart/table UI.
- Missing: `CurationAction`, `CorrectionService`, curation API routes, mapping
  review API routes, sample/assay models, process phase model, persisted analysis
  artifact models, and async worker execution.
- Current query debt: run data, comparison, file data, interpolation, and
  analysis still group or filter public measurements using
  `measurement_metadata["variable_name"]`; they should join `MeasurementType`
  and use `measurement_type_id`/metric code as authoritative identity.

Corrections to the attached draft:

- The comparison UI is no longer merely a shell. Treat it as backend-backed and
  upgrade it in place rather than "promoting" it from placeholder state.
- The repo already has ingestion job models and reprocess endpoints. The async
  worker issue should build on this, not invent job state from scratch.
- Use the repo verification matrix in `docs/verification-commands.md`. The
  frontend README and CI prefer Bun where documented, while many docs still show
  `npm run ...`. Issue bodies below allow either `bun run` or `npm run` when the
  local environment only has one available, but PRs should report what actually
  ran.
- Several old open issues overlap this plan, especially `#173`, `#174`, `#175`,
  `#176`, `#177`, `#181`, `#184`, and `#188`. When filing the queue, update or
  link existing equivalent issues instead of creating duplicate work items.
- The attached draft's "metric version lineage on measurements" is useful for
  reproducibility, but it is an expansion of the current locked metric identity
  contract, which says historical measurement rows continue pointing at mutable
  `MeasurementType` in v1. Keep this as a narrow, nullable lineage field issue
  and do not replace `MetricRevision` or create a second metric-version system.

## Milestone and Labels

Create the milestone:

```text
v0.1-core-data-trust
```

Create missing labels if they do not already exist. Existing labels such as
`agent-ready`, `status:ready`, and `wave:*` may remain, but this queue should use
the explicit goal labels below so the dispatcher can select work deterministically.

```text
goal-ready
goal-blocked
goal-active
area:backend
area:frontend
area:data-model
area:docs
area:analytics
area:ingestion
risk:migration
risk:contract
```

Filed GitHub queue:

| Queue | Issue | URL |
| --- | --- | --- |
| 0 | `[coordination] v0.1 core data trust implementation queue` | https://github.com/sophieships/fermplot-redesign/issues/286 |
| 1 | `Implement CurationAction model and CorrectionService` | https://github.com/sophieships/fermplot-redesign/issues/173 |
| 2 | `Add curation API endpoints` | https://github.com/sophieships/fermplot-redesign/issues/174 |
| 3 | `Add nullable metric lineage fields to normalized and curated measurements` | https://github.com/sophieships/fermplot-redesign/issues/287 |
| 4 | `Refactor public measurement queries to use MeasurementType identity` | https://github.com/sophieships/fermplot-redesign/issues/288 |
| 5 | `Implement mapping review API endpoints` | https://github.com/sophieships/fermplot-redesign/issues/289 |
| 6 | `Add remap_metric correction and reprocessing flow` | https://github.com/sophieships/fermplot-redesign/issues/290 |
| 7 | `Add frontend curation and mapping review surfaces` | https://github.com/sophieships/fermplot-redesign/issues/291 |
| 8 | `Add Sample and AssayResult models` | https://github.com/sophieships/fermplot-redesign/issues/292 |
| 9 | `Add ProcessPhase and event anchor primitives` | https://github.com/sophieships/fermplot-redesign/issues/293 |
| 10 | `Persist AnalysisRun and AnalysisResult` | https://github.com/sophieships/fermplot-redesign/issues/294 |
| 11 | `Refactor growth, yield, productivity, and peak analyses` | https://github.com/sophieships/fermplot-redesign/issues/295 |
| 12 | `Upgrade scientific comparison` | https://github.com/sophieships/fermplot-redesign/issues/296 |
| 13 | `Move ingestion execution behind a worker/job runner` | https://github.com/sophieships/fermplot-redesign/issues/297 |
| 14 | `Add performance indexes and query hardening` | https://github.com/sophieships/fermplot-redesign/issues/298 |
| 15 | `Promote or quarantine placeholder UI surfaces` | https://github.com/sophieships/fermplot-redesign/issues/299 |
| 16 | `Cut v0.1 schema baseline and release-readiness docs` | https://github.com/sophieships/fermplot-redesign/issues/300 |

Issue filing report: `/tmp/fermplot-v01-issue-filing-report.md`.

## Master `/goal` Dispatcher Prompt

Use this prompt after the milestone and issues have been filed. It intentionally
points to durable files and GitHub state instead of embedding the whole plan.

```text
/goal Start from clean main in ~/repos/fermplot-redesign. Work through the FermPlot v0.1-core-data-trust queue without breaking current upload, run-data, comparison, metrics, audit, or no-curation flows.

Read first: PLAN.md, README.md, docs/verification-commands.md, docs/api-inventory.md, docs/contracts/measurement-rw.md, docs/contracts/metric-identity.md, docs/contracts/run-data.md, docs/contracts/run-comparison.md, backend/docs/DATABASE.md, review/PR_REVIEW_WORKFLOW.md, and the GitHub issue titled "[coordination] v0.1 core data trust implementation queue".

Then repeat: select the highest-priority open issue in milestone v0.1-core-data-trust labeled goal-ready and not goal-blocked. Implement exactly that issue on branch goal/<issue-number>-<short-slug>. Keep locked contracts unless the issue explicitly changes them. Add or update migrations, schemas, docs, backend tests, frontend tests, and screenshots when relevant. Run the issue verification commands plus relevant checks from docs/verification-commands.md. Open or update a PR with summary, verification output, migration notes, contract compliance, screenshots/API examples if relevant, and follow-up issues.

After creating each PR, use /sappho-dispatch to dispatch Opus to run /pr-review-toolkit:review-pr against the PR. Fix every valid MUST/HIGH review issue with atomic commits, push, and repeat the Opus review loop until no valid blockers remain. Merge only when CI/checks pass and no valid review blockers remain. Close the issue with PR link and verification evidence, switch back to main, pull, and continue.

Stop and report instead of guessing if a migration could destroy non-regenerable data, a locked-contract conflict appears, credentials/secrets are needed, CI repeatedly fails after documented attempts, security/RBAC scope appears, or two issues require an architectural decision not already made in PLAN.md.

Final acceptance: curated Measurement remains the public read surface, corrections flow through CorrectionService/CurationAction, metric identity uses MeasurementType code/id rather than JSON metadata keys, sparse time-series contracts remain intact, review/mapping workflows are usable, analyses/comparison are reproducible and scientifically cautious, and v0.1 can be created from a fresh database with documented verification.
```

## Operating Rules for Goal Agents

- Start every PR from clean, updated `main`.
- Do not silently expand scope. File follow-up issues for discoveries.
- Do not add direct measurement mutation endpoints that bypass
  `CorrectionService`.
- Do not mutate `MeasurementRaw` except during explicit data-source deletion or
  documented development reset. Reprocessing should create fresh raw/normalized/
  curated rows through the pipeline.
- Do not replace `MetricRevision` with another metric-version system.
- Preserve sparse response contracts for run data and comparison.
- For frontend work, use backend-backed endpoints and Zod validation. Remove or
  clearly quarantine placeholders that imply nonexistent backend behavior.
- Every PR must include verification output. If a command cannot run locally,
  explain why and provide the narrower command that did run.
- Every PR must run the Opus PR review loop described in the master prompt.

## Issue Filing Rules

When creating the GitHub queue:

1. Create the milestone and labels above if missing.
2. Search open issues for equivalent work before creating a new issue.
3. If an equivalent issue exists, update it with this plan's body, labels, and
   milestone instead of duplicating it.
4. If an older issue is related but not equivalent, create the new issue and link
   the older issue under "Related existing issues".
5. Add the tracking issue first, then file child issues in the order below.
6. Add concrete issue numbers back into the tracking issue dependency list.

Likely existing issue links to evaluate:

- `#173` for `CurationAction`
- `#174` for curation/audit APIs
- `#175` for bulk/comparison curated reads
- `#176` for comparison time alignment anchors
- `#177` for derived metrics/versioning
- `#181` for offline assay modeling
- `#184` for export bundle behavior
- `#188` for future change control workflow

## Issue Queue

### 0. [coordination] v0.1 core data trust implementation queue

Labels: `goal-ready`, `area:docs`

Purpose: Source-of-truth queue and status board for the milestone.

Required reading:

- `PLAN.md`
- `README.md`
- `docs/verification-commands.md`
- `docs/api-inventory.md`
- `docs/contracts/measurement-rw.md`
- `docs/contracts/metric-identity.md`
- `docs/contracts/run-data.md`
- `docs/contracts/run-comparison.md`
- `backend/docs/DATABASE.md`
- `review/PR_REVIEW_WORKFLOW.md`

Acceptance criteria:

- Milestone exists.
- Goal labels exist.
- Child issues are filed or equivalent existing issues are updated.
- Tracking issue links every child issue in dependency order.
- Tracking issue includes the master `/goal` prompt and the PR review loop.

Verification:

```bash
gh issue list --milestone v0.1-core-data-trust --state open
gh label list | rg 'goal-ready|goal-blocked|goal-active|area:|risk:'
```

### 1. Implement CurationAction model and CorrectionService

Labels: `goal-ready`, `area:backend`, `area:data-model`, `risk:migration`

Likely existing equivalent: `#173`

Required reading:

- `docs/contracts/measurement-rw.md`
- `backend/app/models/domain.py`
- `backend/app/services/ingestion_pipeline.py`
- `backend/app/api/endpoints/data.py`
- `backend/app/api/endpoints/runs.py`
- `backend/app/api/endpoints/analysis.py`
- `backend/app/services/audit.py`

Scope:

- Add `CurationAction` SQLAlchemy model and Alembic migration.
- Add `backend/app/services/correction_service.py`.
- Support `mark_invalid`, `mark_suspect`, `restore_quality`,
  `add_deviation_note`, `edit_value`, and `reverse_action`.
- Store actor, reason/note, affected measurement IDs or query, before/after
  state, action status, reversal lineage, and audit target metadata.
- Preserve enough before-state to reverse executable actions.
- Write audit events for correction actions.
- Add focused service tests.

Non-goals:

- No frontend UI.
- No approval/e-signature workflow.
- No metric remap yet.
- No raw/normalized row mutation.

Acceptance criteria:

- `MeasurementRaw` and `MeasurementNormalized` are not mutated by corrections.
- Quality changes use only `good`, `suspect`, and `bad`.
- Note-only actions do not mutate measurement values.
- `edit_value` preserves prior curated value and lineage.
- Reversal restores prior curated state and records a new action/audit trail.
- No direct public measurement patch endpoint is introduced.

Verification:

```bash
cd backend
uv run alembic upgrade head
uv run pytest tests/test_curation_service.py tests/test_quality_vocabulary.py
uv run pytest tests/test_ingestion_pipeline.py tests/test_runs_api.py
uv run ruff check .
```

### 2. Add curation API endpoints

Labels: `goal-ready`, `area:backend`, `risk:contract`

Depends on: Issue 1.

Likely existing equivalent: `#174`

Required reading:

- `docs/contracts/measurement-rw.md`
- `backend/app/api/endpoints/data.py`
- `backend/app/api/endpoints/runs.py`
- `backend/app/api/endpoints/audit.py`
- `backend/app/schemas/`

Scope:

- Add `backend/app/api/endpoints/curation.py`.
- Add typed Pydantic request/response schemas.
- Add endpoints for mark invalid/suspect, restore quality, add deviation note,
  edit value, reverse action, and list run curation actions.
- Wire the router in `backend/app/main.py`.
- Use existing auth, actor resolution, and rate-limit patterns.
- Add API tests and rate-limit/auth wiring tests.

Non-goals:

- No frontend UI.
- No metric remap endpoint.
- No duplicate audit-log API.

Acceptance criteria:

- Every endpoint calls `CorrectionService`.
- API responses include action IDs, action status, and affected counts.
- Reversal endpoint restores curated state through the service.
- Existing run-data and comparison reads reflect curation changes because they
  read curated `Measurement`.

Verification:

```bash
cd backend
uv run pytest tests/test_curation_api.py tests/test_get_rate_limits.py
uv run pytest tests/test_runs_api.py tests/test_data_api.py tests/test_upload_endpoint.py
bash ../scripts/discover.sh api
```

### 3. Add nullable metric lineage fields to normalized and curated measurements

Labels: `goal-ready`, `area:backend`, `area:data-model`, `risk:migration`, `risk:contract`

Required reading:

- `docs/contracts/metric-identity.md`
- `backend/app/models/domain.py`
- `backend/app/services/ingestion_pipeline.py`
- `backend/app/api/endpoints/metrics.py`
- `backend/tests/test_metric_versioning_migration.py`

Scope:

- Add nullable integer lineage columns such as
  `MeasurementNormalized.measurement_type_version` and
  `Measurement.measurement_type_version`, or an equivalent explicitly documented
  metadata fallback if columns prove too intrusive.
- Populate lineage during normalize and curate steps from
  `MeasurementType.current_version`.
- Include version fields in diagnostic schemas where useful.
- Add tests proving metric edits do not obscure historical row interpretation.

Non-goals:

- Do not create a parallel metric version table.
- Do not replace `MetricRevision`.
- Do not rewrite existing metric codes.

Acceptance criteria:

- Newly ingested rows store the metric version used by that ingestion pass.
- Reprocessed rows store the version used during reprocessing.
- Existing rows can remain nullable unless a safe backfill exists.
- Metric revision tests continue to pass.

Verification:

```bash
cd backend
uv run alembic upgrade head
uv run pytest tests/test_metric_versioning_migration.py tests/test_ingestion_pipeline.py tests/test_metrics_api.py
uv run ruff check .
```

### 4. Refactor public measurement queries to use MeasurementType identity

Labels: `goal-ready`, `area:backend`, `risk:contract`

Related existing issues: `#175`

Required reading:

- `docs/contracts/run-data.md`
- `docs/contracts/run-comparison.md`
- `backend/app/api/endpoints/runs.py`
- `backend/app/api/endpoints/data.py`
- `backend/app/api/endpoints/analysis.py`
- `backend/app/schemas/runs.py`
- `frontend/src/lib/validation/runs.schema.ts`

Scope:

- Refactor run data, comparison, file data, interpolated data, and analysis
  grouping/filtering to join `MeasurementType`.
- Treat `Measurement.measurement_type_id` plus `MeasurementType.code` as
  authoritative identity.
- Keep API compatibility where possible by continuing to expose `variable_name`
  as metric code and `variable_display_name` as display/source label.
- Keep metadata fallback only for legacy rows that cannot be joined safely.
- Add or confirm indexes that support run/file/type/time access.

Non-goals:

- Do not change sparse response contracts.
- Do not add new comparison alignment modes in this issue.
- Do not remove metadata fields from responses.

Acceptance criteria:

- Public reads no longer depend on `measurement_metadata["variable_name"]` for
  primary grouping or filtering.
- `GET /api/runs/{run_id}/data` still passes sparse contract tests.
- `POST /api/runs/compare` filters by metric code through joined
  `MeasurementType`.
- Analysis role selection uses joined metric identity.
- Frontend schemas/tests remain compatible.

Verification:

```bash
cd backend
uv run pytest tests/test_runs_api.py tests/test_data_api.py tests/test_analysis_api.py
cd ../frontend
bun run test:run -- src/lib/validation/__tests__/runs.schema.test.ts src/lib/api/endpoints/__tests__/runs.test.ts
bun run typecheck
```

### 5. Implement mapping review API endpoints

Labels: `goal-ready`, `area:backend`, `risk:contract`

Depends on: Issues 1-4.

Required reading:

- `docs/contracts/metric-identity.md`
- `backend/app/models/domain.py` (`MetricMapping`)
- `backend/app/services/metric_resolver.py`
- `backend/app/services/ingestion_pipeline.py`
- `backend/app/api/endpoints/metrics.py`

Scope:

- Add endpoints to inspect mappings by run and data source.
- Add endpoints to update mapping metadata and confirm a mapping.
- Include original column, current metric, unit, resolution method, confidence,
  candidates, confirmation state, and source data context.
- Ensure confirmed mappings persist across reprocess.
- Add schemas and backend tests.

Non-goals:

- No frontend UI in this issue.
- No remap/reprocess action yet.
- No broad metric edit workflow.

Acceptance criteria:

- Ambiguous/unreviewed/auto-created mappings are discoverable.
- Confirmed mappings survive data-source reprocess.
- Manual mapping updates use existing metric identity and unit models.
- API output is suitable for a frontend review table.

Verification:

```bash
cd backend
uv run pytest tests/test_metric_mapping_api.py tests/test_metric_mapping.py tests/test_ingestion_pipeline.py
uv run ruff check .
```

### 6. Add remap_metric correction and reprocessing flow

Labels: `goal-ready`, `area:backend`, `risk:contract`

Depends on: Issues 1 and 5.

Related existing issues: `#188`

Required reading:

- `docs/contracts/measurement-rw.md`
- `docs/contracts/metric-identity.md`
- `backend/app/services/ingestion_pipeline.py`
- `backend/app/services/correction_service.py`
- `backend/app/api/endpoints/ingestion.py`

Scope:

- Add `remap_metric` as a `CurationAction` action type.
- Implement remap for a selected `MetricMapping` or data-source column.
- Update mapping through `CorrectionService`.
- Reprocess affected rows using the existing pipeline/reprocess path.
- Record before/after mapping, affected counts, job IDs, and audit entries.
- Support reversal by restoring the previous mapping and reprocessing where
  feasible.

Non-goals:

- No approval workflow.
- No frontend UI beyond schemas/clients if needed for tests.
- No raw row mutation outside the existing reprocess semantics.

Acceptance criteria:

- Remap changes run-data and comparison metric identity.
- Confirmed mappings remain confirmed unless the action explicitly changes that.
- Failed reprocess leaves traceable action/job state and does not silently lose
  prior data.
- Reversal behavior is tested or explicitly documented as unsupported for a
  narrow case.

Verification:

```bash
cd backend
uv run pytest tests/test_metric_remap_curation.py tests/test_ingestion_pipeline.py tests/test_ingestion_api.py tests/test_runs_api.py
```

### 7. Add frontend curation and mapping review surfaces

Labels: `goal-ready`, `area:frontend`

Depends on: Issues 2 and 5.

Required reading:

- `frontend/src/features/runs/`
- `frontend/src/features/data-library/`
- `frontend/src/lib/api/`
- `frontend/src/lib/validation/`
- `docs/api-inventory.md`

Scope:

- Add typed API clients and Zod schemas for curation and mapping endpoints.
- Add run-detail panels/tabs for data quality actions and metric mappings.
- Add core actions: mark invalid/suspect, add deviation note, reverse action,
  confirm mapping.
- Keep edit-value UI behind an explicit confirmation dialog.
- Refresh affected run data after curation actions.
- Add component/API client tests.

Non-goals:

- No full LIMS/sample management UI.
- No approval/e-signature UI.
- No fake clients for nonexistent backend routes.

Acceptance criteria:

- Backend responses are validated with Zod.
- Users can inspect curation history and mapping state from run context.
- Run data refreshes after a curation action.
- Placeholder behavior remains clearly quarantined.

Verification:

```bash
cd frontend
bun run test:run
bun run typecheck
bun run build
```

### 8. Add Sample and AssayResult models

Labels: `goal-ready`, `area:backend`, `area:data-model`, `risk:migration`

Depends on: Wave 1.

Related existing issue: `#181`

Required reading:

- `docs/contracts/metric-identity.md`
- `backend/app/models/domain.py`
- `backend/app/schemas/`
- `frontend/src/features/data-library/lib/category-helpers.ts`

Scope:

- Add `Sample` and `AssayResult` models and migration.
- Capture sample/run linkage, sample identity, sample time, raw time/timezone,
  source, optional event/phase link, method/prep/dilution metadata, quality, and
  validation flags.
- Link assay results to `MeasurementType`, unit, and metric lineage.
- Add read APIs and tests.
- If materializing assay results to curated `Measurement`, make that explicit and
  lineage-preserving.

Non-goals:

- No full sample inventory UI.
- No automatic assay inference from every CSV.
- No context-dependent unit conversion.

Acceptance criteria:

- Assay result links to sample, run, metric, unit, and metric version.
- Existing ingestion remains unaffected.
- Optional curated measurement materialization is traceable.
- API docs/inventory are updated if new routes are public.

Verification:

```bash
cd backend
uv run alembic upgrade head
uv run pytest tests/test_samples_api.py tests/test_assay_results_api.py tests/test_domain_models.py
```

### 9. Add ProcessPhase and event anchor primitives

Labels: `goal-ready`, `area:backend`, `area:data-model`

Depends on: Issue 4. Can start after Wave 1; Issue 8 is useful but not required.

Related existing issue: `#176`

Required reading:

- `backend/app/models/domain.py` (`RunEvent`)
- `backend/app/api/endpoints/runs.py`
- `docs/contracts/run-comparison.md`
- `frontend/src/lib/validation/bioprocess.schema.ts`

Scope:

- Add `ProcessPhase` model for run intervals.
- Link phases to run, phase type, start/end events or timestamps, description,
  and metadata.
- Add endpoints to list/create/update phases.
- Add helper service for event-anchor alignment inputs.
- Add tests.

Non-goals:

- No automatic phase inference.
- No frontend phase editor unless needed for schema tests.
- No new comparison UI behavior in this issue.

Acceptance criteria:

- Runs can define phases such as batch, feed, induction, production, and harvest.
- Event-anchor helper reports missing anchors deterministically.
- Existing run events behavior remains compatible.

Verification:

```bash
cd backend
uv run pytest tests/test_process_phases_api.py tests/test_runs_api.py
```

### 10. Persist AnalysisRun and AnalysisResult

Labels: `goal-ready`, `area:backend`, `area:analytics`, `risk:migration`

Depends on: Issues 3 and 4.

Related existing issue: `#177`

Required reading:

- `backend/app/api/endpoints/analysis.py`
- `backend/app/core/calculations.py`
- `docs/contracts/measurement-rw.md`
- `docs/contracts/metric-identity.md`

Scope:

- Add `AnalysisRun` and `AnalysisResult` models and migration.
- Add an analysis service boundary.
- Store analysis type, method version, parameters, input query or measurement
  IDs, quality filter, warnings, scalar outputs, and series/window outputs.
- Add create/list/get endpoints.
- Keep `/api/analyze/{file_id}` functional as compatibility wrapper or document
  a deprecation path.

Non-goals:

- No frontend redesign.
- No new statistical methods beyond existing behavior.
- No regulatory approval workflow.

Acceptance criteria:

- Growth/yield/peak analysis can be run and later retrieved.
- Outputs include inputs, selected variables, parameters, warnings, and method
  version.
- Existing analysis API tests still pass or are intentionally adapted.

Verification:

```bash
cd backend
uv run pytest tests/test_analysis_results_api.py tests/test_analysis_api.py tests/test_calculations.py
```

### 11. Refactor growth, yield, productivity, and peak analyses

Labels: `goal-ready`, `area:backend`, `area:analytics`

Depends on: Issue 10.

Required reading:

- `backend/app/core/calculations.py`
- `backend/tests/test_calculations.py`
- `backend/app/api/endpoints/analysis.py`
- `docs/contracts/measurement-rw.md`

Scope:

- Move calculation orchestration into testable method/service classes.
- Prefer run-centric analysis; keep file-level endpoint as compatibility wrapper.
- Add productivity calculation.
- Record growth window, diagnostics, and method version.
- Add warnings for unit, basis, method, missing role, missing context, sparse
  data, and low-quality data constraints.
- Add tests for sparse, missing, mismatched, and low-quality inputs.

Non-goals:

- No hidden interpolation of sparse data unless a method explicitly documents it.
- No clinical/perceptual claims.
- No automatic unsafe conversions.

Acceptance criteria:

- Analysis excludes bad-quality measurements by default unless requested.
- Yield/productivity warn or block when units/basis/feed context make
  interpretation unsafe.
- Results remain reproducible through persisted analysis artifacts.

Verification:

```bash
cd backend
uv run pytest tests/test_calculations.py tests/test_analysis_results_api.py tests/test_analysis_api.py
```

### 12. Upgrade scientific comparison

Labels: `goal-ready`, `area:backend`, `area:frontend`, `area:analytics`

Depends on: Issues 4 and 9.

Related existing issues: `#175`, `#176`, `#179`

Required reading:

- `docs/contracts/run-comparison.md`
- `backend/app/api/endpoints/runs.py`
- `frontend/src/features/comparison/comparison-view.tsx`
- `frontend/src/lib/validation/runs.schema.ts`

Scope:

- Extend comparison request with event anchor, phase filter, optional requested
  unit, and compatibility mode (`warn` or `strict`).
- Preserve sparse series and current relative/absolute comparison behavior.
- Add compatibility warnings/errors for unit mismatch, method mismatch, basis
  mismatch, missing anchor, missing phase, and unsafe conversion.
- Upgrade existing backend-backed comparison UI in place to expose new controls,
  warnings, strict-mode failures, and missing series.
- Add backend, frontend schema, and component tests.

Non-goals:

- No dense-grid assumption.
- No automatic context-dependent conversion.
- No hiding missing/incompatible series.

Acceptance criteria:

- Relative and absolute comparison still work.
- Event-anchored comparison works when anchors exist.
- Missing anchors/phases warn or fail according to compatibility mode.
- UI makes warnings and missing series visible.

Verification:

```bash
cd backend
uv run pytest tests/test_run_comparison_api.py tests/test_runs_api.py
cd ../frontend
bun run test:run -- src/features/comparison/__tests__/comparison-view.test.tsx src/lib/validation/__tests__/runs.schema.test.ts
bun run typecheck
bun run build
```

### 13. Move ingestion execution behind a worker/job runner

Labels: `goal-ready`, `area:backend`, `area:ingestion`

Depends on: Issues 1, 5, and 6.

Required reading:

- `backend/app/models/domain.py` (`IngestionJob`)
- `backend/app/api/endpoints/ingestion.py`
- `backend/app/api/endpoints/upload.py`
- `backend/app/services/ingestion_pipeline.py`
- `backend/tests/test_ingestion_api.py`
- `backend/tests/test_upload_endpoint.py`

Scope:

- Reuse existing `IngestionJob` model and job-state APIs.
- Add a worker entrypoint and queue/claim mechanism. Prefer a simple DB-backed
  job claim loop for v0.1 unless a production queue is already configured.
- Make upload create or attach a run and enqueue ingestion, while preserving
  current response compatibility where practical.
- Ensure reprocess jobs use the same queue and mapping/correction semantics.
- Add retry/idempotency/failure-detail tests.

Non-goals:

- No Celery/RQ/Redis requirement unless explicitly justified.
- No semantic ingestion changes outside async execution.
- No breaking existing small-file development flow without compatibility notes.

Acceptance criteria:

- Upload can enqueue ingestion and expose pollable job state.
- Failed jobs retain structured error detail.
- Reprocess uses existing mapping and correction semantics.
- Existing synchronous tests are adapted intentionally, not broken accidentally.

Verification:

```bash
cd backend
uv run pytest tests/test_ingestion_pipeline.py tests/test_ingestion_api.py tests/test_upload_endpoint.py tests/test_integration_upload_measurements.py
```

### 14. Add performance indexes and query hardening

Labels: `goal-ready`, `area:backend`, `risk:migration`

Depends on: Issues 4 and 12.

Required reading:

- `backend/app/models/domain.py`
- `backend/app/api/endpoints/runs.py`
- `backend/app/api/endpoints/data.py`
- `docs/contracts/run-data.md`
- `docs/contracts/run-comparison.md`

Scope:

- Add or confirm indexes for common access paths:
  `measurements(run_id, measurement_type_id, time_hours)`,
  `measurements(file_id, measurement_type_id, time_hours)`,
  `measurements(run_id, quality, time_hours)`,
  `measurements(normalized_measurement_id)`, and raw/normalized indexes needed
  by review workflows.
- Add pagination/windowing or point caps for high-volume endpoints where missing.
- Add query behavior tests and explain-plan smoke tests where practical.

Non-goals:

- No broad schema redesign.
- No premature partitioning unless evidence requires it.
- No frontend performance redesign.

Acceptance criteria:

- Run-data and comparison endpoints remain bounded.
- No new endpoint returns unbounded large result sets without documented limits.
- Existing downsampling/max-point behavior is covered by tests.

Verification:

```bash
cd backend
uv run alembic upgrade head
uv run pytest tests/test_runs_api.py tests/test_data_api.py tests/test_run_comparison_api.py
```

### 15. Promote or quarantine placeholder UI surfaces

Labels: `goal-ready`, `area:frontend`, `area:docs`

Required reading:

- `README.md`
- `docs/api-inventory.md`
- `frontend/src/app/`
- `frontend/src/features/`
- `frontend/src/lib/api/`

Scope:

- Audit Projects, Equipment, Reports, Team, placeholder API clients, and any
  stale comparison placeholder language.
- Keep backend-backed comparison surfaces active.
- Promote only surfaces that have real backend routes/models.
- Quarantine or label placeholders so users are not offered fake actions.
- Update `README.md` and `docs/api-inventory.md` to match source.

Non-goals:

- No new backend models just to satisfy placeholders.
- No removal of a user-visible feature without documenting why.
- No major design refresh.

Acceptance criteria:

- No promoted frontend action calls a nonexistent backend route.
- Placeholder modules are clearly planned/unavailable or hidden.
- API inventory matches source discovery.

Verification:

```bash
cd frontend
bun run test:run
bun run typecheck
bun run build
cd ..
bash scripts/discover.sh api
```

### 16. Cut v0.1 schema baseline and release-readiness docs

Labels: `goal-ready`, `area:backend`, `area:docs`, `risk:migration`

Depends on: all core schema issues.

Required reading:

- `backend/docs/DATABASE.md`
- `backend/alembic/versions/`
- `docs/verification-commands.md`
- `README.md`
- `backend/README.md`
- `frontend/README.md`

Scope:

- Review migrations after core schema work lands.
- Cut a clean v0.1 baseline only if the repo's pre-v0.1 policy still allows it.
- Verify fresh database creation and seed/reference data.
- Update database/API docs and release checklist.
- Document upload -> ingest -> review -> curate -> analyze -> compare
  verification path.

Non-goals:

- Do not destroy non-regenerable data.
- Do not hide migration risk.
- Do not change locked contracts without a separate decision issue.

Acceptance criteria:

- Fresh DB can be built with Alembic.
- Seed/reference data works.
- Core v0.1 happy path is documented and verified.
- No stale docs contradict source or discovery output.

Verification:

```bash
cd backend
uv run alembic downgrade base
uv run alembic upgrade head
uv run pytest
cd ../frontend
bun run test:run
bun run typecheck
bun run build
cd ..
bash scripts/discover.sh
```

## PR Body Template

Every implementation PR should include:

~~~markdown
## Summary

- What changed
- Which issue this closes

## Contract compliance

- Public read surface:
- Metric identity:
- Curation/correction:
- Migration/data preservation:
- Sparse time-series contract:

## Verification

Commands run:

```bash
...
```

Results:

```text
...
```

## Migration notes

- ...

## Screenshots or API examples

If frontend/API behavior changed.

## Follow-up issues

- #...

## Review loop

- Opus `/pr-review-toolkit:review-pr` run:
- Valid blockers fixed:
- Remaining accepted risk:
~~~
