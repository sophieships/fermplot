# FermPlot Issue Breakdown Review Follow-up

Reviewed against:
- `docs/issue-breakdown.md`
- `docs/issue-breakdown-review.md`
- live GitHub open issues from `gh issue list --state open` on 2026-03-21
- current repo state under `backend/` and `frontend/`

## Bottom line

`docs/issue-breakdown.md` is directionally strong, but I do not think it is safe yet to use it as the only dispatch document for coding agents. The biggest remaining risk is not bad ideas; it is missing repo-specific foundations that the current issue tree still assumes already exist.

The most important missing foundations are:

1. the runs frontend is still mock-data based and there is no run detail route,
2. the backend has no real user identity model and only returns API-key-derived actor strings,
3. the canonical read/write model for curated vs normalized measurements is still undefined,
4. uploads cannot currently attach new data sources to an existing run,
5. upload/ingestion does not populate `Run.run_start_ts_utc` or `Run.run_end_ts_utc`.

If those five items are not reflected in the GitHub issue structure, implementation agents will make contradictory choices.

## New repo facts that should be encoded in the issue tree

- The runs frontend is not wired to the backend yet. `frontend/src/features/runs/runs-view.tsx` loads `getMockRunsData()`, and there is no `runsAPI` client under `frontend/src/lib/api/endpoints/`.
- There is no run detail page. The app has `frontend/src/app/(dashboard)/runs/page.tsx`, but there is no `frontend/src/app/(dashboard)/runs/[id]/page.tsx`.
- The current runs UI type contract does not match the backend. `frontend/src/features/runs/types/index.ts` expects `experimentName`, `cellLine`, `processControl`, `vesselVolume`, and inlined measurements, while `backend/app/schemas/runs.py` only returns run summary/detail fields plus separate data/event endpoints.
- The analytics area is still partly demo/placeholder. `frontend/src/features/analytics/lib/data.ts` loads demo JSON, and the exported `analyticsAPI`, `bioprocessAPI`, and `equipmentAPI` modules are placeholder clients that are currently unused.
- The metric library is a real vertical slice. The metrics UI uses the live backend and edits metrics by `code`, not by `id`.
- Frontend admin gating for metrics is currently local-storage based in `frontend/src/lib/metrics-admin.ts`, not backend permission based.
- Backend auth currently returns an API-key-derived actor string from `backend/app/core/auth.py`; there is no `User`, no role assignment model, and no current-user endpoint.
- Uploads always create a new `Run` and a new `DataSource` in `backend/app/api/endpoints/upload.py`; there is no way to upload an additional source into an existing run.
- Uploads do not currently populate `Run.run_start_ts_utc` or `Run.run_end_ts_utc`.
- Read APIs currently use curated `Measurement` rows in `backend/app/api/endpoints/data.py` and `backend/app/api/endpoints/runs.py`, while the quality/rules work is spec'd against `MeasurementNormalized`.
- Existing analysis code already computes growth rate, yield, and peaks in `backend/app/api/endpoints/analysis.py` and `backend/app/core/calculations.py`.
- The `Unit` model already has `conversion_factor` and `base_unit_id`, so `#168` is proposing a second conversion system unless the issue is rewritten.
- The frontend user schema already uses `technician` while `#186` proposes `operator`, so the role vocabulary is not currently consistent.

## High-priority updates to make in `issue-breakdown.md`

### Global updates

- Add a "foundational prerequisites" section near the top of the document.
- Add a "do not dispatch in parallel until the contract is fixed" note for these clusters:
  - `#165/#166/#168`
  - `#171/#172/#173/#174/#188`
  - `#175/#176/#178/#179/#180`
  - `#186/#187/#188`
- Replace hardcoded migration filenames with "create the next Alembic revision at implementation time" anywhere parallel work is expected.
- Add a standing rule that every backend issue must name its canonical source tables and every frontend issue must name whether it is using mock data, an existing API, or a new API.

### Issue-specific updates

#### #139 Immutable audit log enforcement

- Call out that the repo already has DB-role-based append-only protection in `backend/alembic/versions/0006_security_baseline.py`. The issue should say whether a trigger is defense in depth or a replacement mechanism.
- Add explicit exclusions for read-event logging so audit-log reads and schema/docs reads do not recursively spam the log.
- Merge the audit query API design with `#174` so there is only one authoritative `GET /api/audit-logs` issue.

#### #142 API inventory and gap matrix

- Expand the cleanup scope to remove placeholder re-exports from `frontend/src/lib/api/index.ts`, not just the individual placeholder modules.
- State explicitly that future comparison work should not extend the placeholder batch-oriented `analytics.ts`, `bioprocess.ts`, or `equipment.ts` clients.
- Document that the metrics API client is already real, but the runs/comparison/equipment clients are not.

#### #152 Rate limiting

- Update the doc to acknowledge that `DATA_LIMIT` already exists in `backend/app/core/rate_limit.py`.
- Broaden the endpoint list. The remaining work is not just `data.py`; it includes unaudited GET routes in `runs.py`, `metrics.py`, `settings.py`, `docs.py`, and `ingestion.py`.

#### #162 Idempotent reprocessing

- Add a checksum index/lookup plan on `data_sources`, because upload-level dedup will need efficient matching.
- Define the behavior for:
  - same checksum, same intended run,
  - same checksum, different intended run,
  - same bytes but explicit force-reprocess,
  - same file with different user-confirmed metric mappings.
- Keep the doc explicit that current duplicate detection in `IngestionPipeline._find_completed_job()` only works inside a single existing `data_source_id`; it does not prevent duplicate `Run` and `DataSource` creation.

#### #164 RunMetric FK fix

- Note that `RunMetric` is currently not used by any endpoint or frontend code. This is mostly schema cleanup today, not an active API migration.

#### #165 Metric qualifier fields

- Add required changes to `backend/app/core/csv_processor.py`, `backend/app/services/metric_resolver.py`, and `backend/app/api/endpoints/metrics.py`, not just the model/migration/schema.
- Define the uniqueness rule when two metrics share a display name but differ by qualifier.
- Define how auto-created metrics are handled when qualifiers are unknown at ingest time.

#### #166 Metric versioning

- Force one design choice:
  - mutable `MeasurementType` row plus separate revision table, or
  - immutable versioned metric rows with a stable family identifier.
- If the acceptance remains "historical measurements reference the metric definition version they were created with", then the issue must add schema work for every table that currently points at `measurement_types`: at minimum `Measurement`, `MeasurementNormalized`, `RunMetric`, and likely `MetricMapping`.
- Reconcile this issue with `#188` before dispatch so there is only one metric-history implementation.

#### #168 Unit normalization

- Decide whether to extend the existing `Unit` model or introduce a new conversion table that clearly supersedes `conversion_factor` and `base_unit_id`.
- Remove the fixed `mmHg <-> % DO` example; that is not a safe generic linear conversion.
- Call out that inverse conversion logic must support offsets, not just `1/factor`.

#### #171 and #172 Data quality

- Choose one quality vocabulary across the repo. Right now the code already has `quality` and `validation_flags`.
- Decide which table is the canonical read model for flagged data:
  - curated `measurements`,
  - normalized `measurements_normalized`,
  - or a shared read service that joins or merges both.
- If curated `Measurement` remains the main read surface, then the quality issues need to specify how normalized flags propagate into curated rows and into run/data/bulk endpoints.
- Define the shared persisted flag shape before parallelizing rule implementations.

#### #173 and #174 Curation

- The current proposal mostly defines a curation ledger, not the actual data mutation semantics. Update the issue tree to say whether curation actions:
  - only record intent/history,
  - or also mutate data.
- If they mutate data, specify exactly which tables are authoritative for each action type:
  - `mark_invalid`,
  - `remap_metric`,
  - `add_deviation_note`.
- Add reversal behavior at the data layer, not only at the curation-record layer.
- Merge the audit-log query endpoint with `#139`.

#### #175 and #176 Comparison data and alignment

- Decide whether the comparison backend should extract shared logic from the existing curated-data run endpoints or pivot to normalized data behind a new service.
- Expand the response contract to include unavailable runs/metrics and deterministic truncation order.
- Add a prerequisite or fallback for run-start alignment. Current uploaded runs do not get `run_start_ts_utc`, so `alignment_mode="run_start"` will often have no anchor unless the repo adds a backfill or population rule first.
- Define whether `run_start` falls back to earliest timestamped measurement when `Run.run_start_ts_utc` is null.

#### #177 Derived metrics

- Reuse or extract the existing `BioprocessCalculator` and current analysis endpoint logic instead of implementing a second analytics stack.
- Define cache invalidation triggers for:
  - reprocessing,
  - metric remaps,
  - data corrections,
  - quality or curation edits.
- Define whether freshness is based on source-row timestamps, latest ingestion job, or latest curated measurement mutation.

#### #178, #179, and #180 Comparison frontend

- Explicitly say these issues cannot rely on the placeholder batch-oriented analytics clients.
- Add a dependency on a real runs frontend foundation:
  - live runs API client,
  - URL-safe DTO adapter,
  - run detail route,
  - shared comparison entry-point state.
- Decide whether the comparison route lives under the analytics section as a dedicated run-centric surface or whether the broader analytics page is also being rewritten away from demo data.

#### #181 Offline assay data

- Add a prerequisite for attaching uploads to an existing run. Assay CSV ingestion cannot work through the current upload flow because `upload_file()` always creates a brand new run.
- Define whether assay CSVs use:
  - the main upload endpoint with a mode or source flag,
  - or a dedicated assay-upload endpoint.
- Define how assay timestamps map to absolute time when the parent run has no populated `run_start_ts_utc`.

#### #182 and #183 Calibration and equipment

- Make `#183` a hard dependency for any calibration-status feature that evaluates instruments in run context.
- Decide whether the existing placeholder equipment client shape is the intended long-term contract or whether `#142` should remove it first.
- Keep the calibration and equipment API naming aligned before dispatch.

#### #184 Run export bundle

- Add an explicit dependency on the new run detail page if the export entry point is intended to live there.
- Define whether original file export looks up files through `UploadedFile`, `DataSource`, or both once multi-source-per-run is supported.

#### #185 Experiment grouping and campaign views

- Resolve `projects` vs `experiments` naming before dispatch. The current frontend route and nav is `/projects`, while the backend model is `Experiment`.
- Decide whether the runs API needs to return experiment names directly. The current `RunSummary` only includes `experiment_id`, but the frontend mock runs model groups by experiment name.
- Define whether aggregate experiment metrics read from curated measurements, normalized measurements, or derived metrics.

#### #186 RBAC

- Add a prerequisite identity layer instead of treating roles as if users already exist.
- Replace the frontend `metrics_admin_token` gate with real permission-driven UI checks as part of this issue or its prerequisite.
- Normalize the role vocabulary across repo surfaces (`operator` vs `technician`) before opening implementation sub-issues.

#### #187 and #188 Approval and change control

- Add an explicit day-one action matrix: which writes are approval-gated immediately.
- State which current write paths stop applying direct mutations and instead create pending change and approval artifacts.
- Reconcile `#188` metric versioning with `#166`.
- Reconcile measurement correction history with `#173` and `#174` so there is one authoritative correction path.
- If `#173`, `#174`, and `#188` are not expanded to define actual measurement-edit execution, create a separate foundation issue for measurement corrections.

## New parent issues I recommend creating

### 1. Runs frontend foundation

Reason:
The runs surface is still mock-data based, there is no runs API client, and there is no run detail route. `#180`, `#181`, `#182`, `#183`, `#184`, and `#185` all assume this foundation already exists.

Recommended scope:

- add a real runs API client,
- adapt backend run DTOs into frontend run view models,
- replace `getMockRunsData()` in `RunsView`,
- create `/runs/[id]` and a reusable run detail shell,
- add a shared run chart and data panel backed by existing run endpoints.

### 2. User identity foundation for RBAC and compliance

Reason:
`#186`, `#187`, and `#188` need real users, role assignments, and approver identities. The backend currently only returns an API-key-derived actor string.

Recommended scope:

- `User` or subject model,
- current-user endpoint and frontend current-user source,
- shared principal shape for audit, approvals, and permission checks,
- migration path from API-key actor strings.

### 3. Upload additional data sources into an existing run

Reason:
The `DataSource` model already implies multi-source runs, but the upload endpoint always creates a new run. This blocks assay CSV ingestion and other future multi-source workflows.

Recommended scope:

- endpoint contract for uploading into an existing `run_id`,
- dedup semantics per run and per source,
- provenance rules for original files and reprocessing.

### 4. Populate and backfill run temporal boundaries

Reason:
`run_start_ts_utc` and `run_end_ts_utc` are not currently populated during upload, but comparison alignment, experiment date ranges, export summaries, and calibration staleness all need them.

Recommended scope:

- populate run start and end during ingestion,
- backfill existing runs from measurement timestamps,
- define fallback behavior when only `time_hours` exists.

### 5. Measurement correction execution surface

Reason:
The repo has no real measurement update or correction endpoint today, but `#173`, `#174`, and `#188` all assume data corrections can be applied.

Recommended scope:

- define the mutation endpoint or service for curated measurement corrections,
- define lineage back to normalized and raw data,
- define reversal semantics and audit hooks.

If you prefer not to add a fifth parent issue, then this scope needs to be folded explicitly into `#173`, `#174`, and `#188` before dispatch.

## Recommended dispatch order

1. `#142`, plus the new foundation issues for runs frontend, user identity, upload-to-existing-run, and run temporal boundaries.
2. `#152`, `#156`, `#162`, and `#164`.
3. Lock the metric identity and unit contract, then do `#165`, `#166`, and `#168`.
4. Lock the canonical read model and curation contract, then do `#171`, `#172`, `#173`, and `#174`.
5. Finish `#139` once the audit query surface and actor story are consistent enough to avoid rework.
6. Do `#175`, `#176`, and `#177`, then `#180`, `#178`, and `#179`.
7. Do `#181`, `#182`, `#183`, `#184`, and `#185`.
8. Finish `#186`, `#187`, and `#188` after the identity foundation and audit/change contracts are stable.

## Agent-dispatch checklist

Before turning any issue into an agent task, make sure the issue text answers all of these:

- What exact files or modules are in scope?
- Which existing API, DB, and UI surfaces are authoritative?
- Is the task allowed to create new routes and tables, or must it extend existing ones?
- What request shape, response shape, and error behavior are required?
- What data backfill or migration behavior is required?
- What tests are mandatory?
- What other open issues are hard blockers vs soft follow-ons?

If any of those are missing, the issue is not agent-ready yet.
