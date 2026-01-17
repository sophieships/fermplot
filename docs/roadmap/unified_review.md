# Unified Roadmap Review (Evidence-Backed)

This memo merges two reviews and retains only points confirmed in this repo.
Each finding includes explicit evidence (file and line references), rationale,
and impact so a third reviewer can validate quickly.

## Evidence Base

Reviewed documentation:
- `docs/roadmap/ARCHITECTURE_ROADMAP.md`
- `docs/roadmap/ALL_PHASES_PLAN.md`
- `docs/roadmap/phase_0/PLAN.md`
- `docs/roadmap/phase_0/domain-contract.md`
- `docs/roadmap/phase_0/time-model.md`
- `docs/roadmap/phase_0/api-inventory.md`
- `docs/roadmap/phase_0/alignment-notes.md`
- `docs/roadmap/phase_0/governance-notes.md`
- `docs/roadmap/phase_1/PLAN.md` through `docs/roadmap/phase_7/PLAN.md`
- `docs/FEATURE_ROADMAP.md`

Reviewed code (non-exhaustive):
- `backend/app/core/csv_processor.py`
- `backend/app/models/domain.py`
- `backend/app/api/endpoints/{upload,data,analysis}.py`
- `frontend/src/lib/api/endpoints/{analytics,bioprocess,equipment,files,metrics}.ts`
- `frontend/src/features/analytics/hooks/{use-bioprocess-data,use-analysis}.ts`
- `frontend/src/features/upload/components/file-upload.tsx`

## Confirmed Findings (Ordered by Severity)

### 1) Critical - Absolute timestamps and provenance are discarded in ingestion

Evidence:
- Timestamp columns are parsed to UTC, then converted to relative hours, and the
  timestamp value is deleted. `backend/app/core/csv_processor.py:116`
  `backend/app/core/csv_processor.py:132`
- Measurements store only `time_hours`. `backend/app/models/domain.py:345`
- Upload writes only `time_hours` into curated measurements. `backend/app/api/endpoints/upload.py:137`

Rationale:
- Without storing `ts_utc`, `ts_raw`, timezone, or time source, there is no way
  to reconstruct absolute time or time authority after the fact.

Impact:
- Phase 1 migration will require re-ingesting raw files or accepting NULL
  `ts_utc` for historical data, which breaks absolute-time alignment and
  auditability goals.

### 2) High - Domain model and APIs are still file-centric

Evidence:
- Measurements reference `uploaded_files` via `file_id`; no Run/Experiment
  models exist in code. `backend/app/models/domain.py:341`
- Data and analysis endpoints are keyed by `file_id`. `backend/app/api/endpoints/data.py:43`
  `backend/app/api/endpoints/analysis.py:64`

Rationale:
- Run-centric semantics (events, alignment anchors, experiment grouping) cannot
  be expressed without the Run entity being the primary anchor.

Impact:
- Phase 1 is a breaking migration, not a small additive change; all query paths
  and ingestion flows will need to be updated.

### 3) High - Frontend/backed API drift persists, including upload path mismatch

Evidence:
- Backend upload endpoint is `/api/upload`. `backend/app/api/endpoints/upload.py:49`
- Frontend `filesAPI.upload` targets `/files/upload`. `frontend/src/lib/api/endpoints/files.ts:24`
- Placeholder endpoints are explicitly listed for analytics/bioprocess/equipment/files.
  `docs/roadmap/phase_0/api-inventory.md:51`

Rationale:
- Exposed placeholder endpoints create false confidence and encourage UI features
  to rely on non-existent API contracts.

Impact:
- Any UI feature using these placeholders will fail at runtime; the upload path
  mismatch already creates divergent behavior between UI modules.

### 4) High - Direct fetch calls bypass the shared API client and schemas

Evidence:
- Analytics data calls `/api/data/{file_id}` and `/api/data/{file_id}/interpolated`
  with `fetch`. `frontend/src/features/analytics/hooks/use-bioprocess-data.ts:46`
- Analysis uses `fetch` for `/api/analyze/{file_id}`. `frontend/src/features/analytics/hooks/use-analysis.ts:56`
- Upload flow uses `fetch` for `/api/settings/timezone/default` and `/api/upload`.
  `frontend/src/features/upload/components/file-upload.tsx:41`
  `frontend/src/features/upload/components/file-upload.tsx:93`

Rationale:
- `apiClient` provides centralized error handling, retry behavior, and Zod schema
  validation; direct fetch bypasses those safeguards.

Impact:
- Inconsistent error handling and schema drift risk as endpoints evolve.

### 5) High - Metric resolution decisions are not persisted for replay

Evidence:
- Phase 2 explicitly states mapping history is not persisted. `docs/roadmap/phase_2/PLAN.md:17`
- Phase 3 requires a mapping table linking DataSource -> Metric. `docs/roadmap/phase_3/PLAN.md:25`
- Upload only stores `resolution_status` in metadata, not a durable mapping table.
  `backend/app/api/endpoints/upload.py:99`

Rationale:
- If metric aliases or resolution logic change, reprocessing the same file can
  yield different mappings without a persisted resolution record.

Impact:
- The Phase 2 replayability goal is not achievable until mapping persistence
  exists.

### 6) Medium - Unit normalization is not enforced during ingestion

Evidence:
- Upload stores values and unit_id but does not convert values. `backend/app/api/endpoints/upload.py:132`
- Phase 3 requires unit normalization in the pipeline. `docs/roadmap/phase_3/PLAN.md:10`

Rationale:
- Cross-run comparisons assume consistent units; storing heterogeneous units
  without conversion makes aggregated analytics unreliable.

Impact:
- Multi-run analytics will be misleading unless conversion is applied or data
  is flagged as unnormalized.

### 7) Medium - Phase 1 migration plan lacks concrete `ts_utc` backfill rules

Evidence:
- Phase 1 backfill instructions end at "Populate ts_utc when possible" without
  defining the decision logic. `docs/roadmap/phase_1/PLAN.md:30`

Rationale:
- Existing uploads that only have relative hours cannot derive `ts_utc` without
  run_start metadata or source timestamps.

Impact:
- Migration behavior is underspecified and could lead to inconsistent data
  quality across runs.

### 8) Medium - Sequencing risk between Phase 2 and Phase 3

Evidence:
- Phase 2 defines a "Normalize" stage. `docs/roadmap/phase_2/PLAN.md:50`
- Phase 3 introduces unit conversion and mapping persistence. `docs/roadmap/phase_3/PLAN.md:10`

Rationale:
- Normalization logic implemented in Phase 2 is likely to be revisited once
  Phase 3 introduces conversions and mapping persistence.

Impact:
- Potential rework or duplicated logic in the pipeline stages.

### 9) Medium - Bulk multi-run data endpoint is deferred to Phase 5

Evidence:
- Phase 1 API changes do not mention bulk data endpoints. `docs/roadmap/phase_1/PLAN.md:63`
- Phase 5 introduces `/runs/data/bulk`. `docs/roadmap/phase_5/PLAN.md:20`

Rationale:
- Multi-run comparison development depends on bulk data retrieval; delaying the
  endpoint slows frontend progress or forces stubs.

Impact:
- Multi-run analytics feature delivery could be blocked until Phase 5.

### 10) Low - RunEvent taxonomy is referenced but not enumerated

Evidence:
- Phase 1 expects an `event_type` taxonomy. `docs/roadmap/phase_1/PLAN.md:48`
- Domain contract lists examples but no canonical enum. `docs/roadmap/phase_0/domain-contract.md:18`

Rationale:
- Alignment anchors and analytics require a stable event taxonomy.

Impact:
- Divergent event naming across teams or integrations.

## Corrections to Prior Review (Stale Claims)

### Phase 0 deliverables exist (but plan says they do not)

Evidence:
- Phase 0 plan states "These files are not yet created." `docs/roadmap/phase_0/PLAN.md:120`
- The files exist and contain content; line counts from `wc -l` in this repo:
  - `docs/roadmap/phase_0/domain-contract.md` (112)
  - `docs/roadmap/phase_0/time-model.md` (83)
  - `docs/roadmap/phase_0/api-inventory.md` (79)
  - `docs/roadmap/phase_0/alignment-notes.md` (44)
  - `docs/roadmap/phase_0/governance-notes.md` (56)
- Files start with normal content. `docs/roadmap/phase_0/domain-contract.md:1`
  `docs/roadmap/phase_0/time-model.md:1`
  `docs/roadmap/phase_0/api-inventory.md:1`
  `docs/roadmap/phase_0/alignment-notes.md:1`
  `docs/roadmap/phase_0/governance-notes.md:1`

### Metrics router already exists

Evidence:
- `metrics` router is included in the app. `backend/app/main.py:24`
- `docs/FEATURE_ROADMAP.md` still includes instructions to add it.
  `docs/FEATURE_ROADMAP.md:920`

### Ambiguous mapping warnings are shown in the upload UI

Evidence:
- Upload UI renders `ResolutionStatusDisplay`, including ambiguous cases.
  `frontend/src/features/upload/components/file-upload.tsx:291`

### Metric library fields already exist in the model

Evidence:
- `MeasurementType` includes `alternative_names`, `measurement_category`,
  `is_active`, `is_reviewed`, and `is_timeseries`. `backend/app/models/domain.py:166`
- `MetricHierarchy` exists. `backend/app/models/domain.py:182`

## Items Not Directly Verified

The exact count of placeholder endpoints in the frontend was not re-counted.
This review relies on the explicit placeholder list in
`docs/roadmap/phase_0/api-inventory.md:51` rather than a numeric total.

## Assumptions Verified

These were validated against code and docs to avoid carrying forward
unverified assumptions.

- Phase 0 is documentation-first, but not code-free: it explicitly allows
  "minor refactors." `docs/roadmap/phase_0/PLAN.md:4`
- Migrations are not strictly forward-only: each migration includes a
  `downgrade()` function. `backend/alembic/versions/0001_initial_baseline.py:23`
  `backend/alembic/versions/0002_minimal_core_schema.py:132`
  `backend/alembic/versions/0003_add_metric_library_fields.py:137`
- Single-tenant is implied: no org/tenant fields are present in models and
  Phase 7 does not describe tenant isolation. `backend/app/models/domain.py`
  `docs/roadmap/phase_7/PLAN.md`
- Ingestion is synchronous today: upload calls `CSVProcessor.process_file`
  inline and there is no queue library referenced in backend code.
  `backend/app/api/endpoints/upload.py:89`

## Decision Resolutions (Open Questions)

These decisions resolve the four open questions called out in the reviews. They
should be treated as baseline assumptions for Phase 1+ planning.

1) Run vs Experiment structure
- Decision: Use Experiment parent + Run child, with nullable `experiment_id` for
  MVP so Runs can exist without a parent Experiment.
- Rationale: Matches lab reality (campaigns/DOE) while keeping MVP flexible.
- Tradeoffs: Slightly more schema complexity; UI must handle ungrouped runs.

2) Legacy `ts_utc` handling
- Decision: For legacy data that only has `time_hours`, set `ts_utc` to NULL and
  preserve `time_hours` as authoritative relative time.
- Rationale: Avoids synthetic absolute times that imply false provenance.
- Tradeoffs: Legacy runs cannot be aligned by absolute time without re-ingest.

3) Unreviewed metric visibility
- Decision: Data mapped to `is_reviewed=false` metrics remains visible but is
  flagged in API responses and the UI.
- Rationale: Preserves scientific access while signaling governance status.
- Tradeoffs: Requires UI/UX to surface flags; risk of users ignoring warnings.

4) Phase 5 performance targets
- Decision: Set initial limits to drive API and UI design.
  - Max runs per request: 25 soft, 50 hard
  - Max points per run: 5,000
  - Response size: <= 50 MB, with `truncated=true` when capped
  - Target latency: <= 2s for 20 runs x 1,000 points (dev), <= 5s worst-case
- Rationale: Prevents over-fetching and anchors downsampling strategy.
- Tradeoffs: Limits may feel restrictive; requires transparent truncation UX.

## Documentation Consistency Note

The Phase 0 plan should be updated to remove the "not yet created" line to
prevent confusion. Evidence at `docs/roadmap/phase_0/PLAN.md:120`.

## Unified Plan Adjustments (Based on Verified Assumptions)

These are small plan tweaks to reflect verified behavior and reduce ambiguity.

- **Phase 0 scope:** explicitly list the allowed "minor refactors" (API path
  alignment, moving direct fetches to `apiClient`) so Phase 0 is not interpreted
  as doc-only. `docs/roadmap/phase_0/PLAN.md:4`
- **Phase 1 migration runbook:** add downgrade testing or explicit
  backup/restore steps; downgrades exist but are not documented or exercised.
  `backend/alembic/versions/0001_initial_baseline.py:23`
- **Tenant model decision:** record whether single-tenant is intentional; if
  multi-tenant is expected, schedule org/tenant modeling before Phase 7 to
  avoid late schema churn. `docs/roadmap/phase_7/PLAN.md`
- **Ingestion constraints:** document synchronous ingestion and add a Phase 2
  decision gate for async processing or maximum supported file size/timeout.
  `backend/app/api/endpoints/upload.py:89`
