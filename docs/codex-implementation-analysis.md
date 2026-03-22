# Codex Implementation Analysis

Generated 2026-03-21 after:

- running `bash scripts/discover.sh`
- reading `docs/issue-breakdown.md`
- reading `docs/issue-breakdown-review.md`
- reading `docs/issue-breakdown-review-followup.md`
- validating claims against the live repo under `backend/` and `frontend/`

## Repo-validated current state

These points materially affect dispatch planning:

- Backend models currently include `Unit`, `MeasurementType`, `Measurement`, `RunMetric`, `AuditLog`, `Experiment`, `Run`, `RunEvent`, `DataSource`, `IngestionJob`, `MetricMapping`, `MeasurementRaw`, and `MeasurementNormalized` in `backend/app/models/domain.py`.
- `Unit` already has `conversion_factor` and `base_unit_id`. `#168` is therefore proposing a second conversion system unless it is explicitly framed as a replacement or extension.
- `MeasurementNormalized` already has `quality` and `validation_flags` on table `measurements_normalized`; the issue docs’ proposed `quality_status` / `quality_reasons` vocabulary is not aligned with the live schema.
- Curated read APIs still read from `measurements`, not `measurements_normalized`. `backend/app/api/endpoints/data.py` is file-scoped by `file_id`; `backend/app/api/endpoints/runs.py` is run-scoped by `run_id`.
- Uploads already compute a SHA-256 checksum, but it is stored on `DataSource.checksum`, not on `UploadedFile`.
- Uploads always create a new `Run` and a new `DataSource` in `backend/app/api/endpoints/upload.py`; there is no path to attach another source to an existing run.
- Upload ingestion does not populate `Run.run_start_ts_utc` or `Run.run_end_ts_utc`.
- The upload flow currently deletes the uploaded file after success via `_cleanup_upload_file(file_path)`. That means reprocessing and “export original source files” do not currently have durable source files to read back.
- `IngestionPipeline.reprocess()` expects the original uploaded file path to still exist. In current code that is likely broken after a successful upload cleanup.
- Auth is API-key based. `backend/app/core/auth.py` returns an actor string like `api_key:abcdef123456`; there is no `User`, `Role`, `Permission`, current-user endpoint, or identity model.
- The current migration head is effectively `0010_ingestion_job_actor.py`. Parallel work that hardcodes later revision filenames will collide quickly.
- The metrics vertical slice is live end-to-end. `frontend/src/lib/api/endpoints/metrics.ts` maps to real backend routes in `backend/app/api/endpoints/metrics.py`.
- The runs frontend is not live. `frontend/src/features/runs/runs-view.tsx` loads `getMockRunsData()` from `frontend/src/features/runs/lib/mock-data.ts`, and there is no `runsAPI` client.
- The runs UI data contract is mock-specific and does not match `backend/app/schemas/runs.py`.
- The analytics page is mixed mode: it can show real uploaded-file data through `/api/data/{file_id}` and `/api/analyze/{file_id}`, but comparison/grid content still loads demo JSON from `frontend/src/features/analytics/lib/data.ts`.
- `/equipment`, `/projects`, `/reports`, and `/team` routes exist, but their feature views are `ComingSoon` placeholders.
- There is no `frontend/src/app/(dashboard)/runs/[id]/page.tsx`, no `/analytics/compare` route, no change-control page, and no approvals page.
- Existing analysis logic already computes growth rate, yield, and peaks in `backend/app/api/endpoints/analysis.py` and `backend/app/core/calculations.py`.
- Quality vocabulary is already inconsistent in the live codebase: the DB constraint on `measurements.quality` allows `good|suspect|bad`, while the staged ingestion pipeline writes `questionable` to normalized rows and then propagates that value into curated `Measurement` rows.

## A. Foundation Gaps

### Validation of the 5 proposed new parent issues

| Proposed foundation issue | Validation | Why it is required now | Repo evidence |
|---|---|---|---|
| Runs frontend foundation | Valid and required | `#180`, `#181`, `#182`, `#183`, `#184`, and `#185` assume live run navigation and a run detail shell that do not exist. | `frontend/src/features/runs/runs-view.tsx` uses mock data; no `frontend/src/app/(dashboard)/runs/[id]/page.tsx`; no runs API client |
| User identity foundation for RBAC/compliance | Valid and required | `#186`, `#187`, and `#188` need principals, role assignments, approver identity, and current-user state; the repo only has API-key actors. | `backend/app/core/auth.py`; no `User`/`Role`/`Permission` models anywhere in `backend/app/models` |
| Upload additional data sources into an existing run | Valid and required | `DataSource` already models multi-source runs, but the only upload flow always creates a fresh run. This blocks assay uploads and future multi-source provenance. | `backend/app/models/domain.py` has `DataSource.run_id`; `backend/app/api/endpoints/upload.py` always inserts a new `Run` |
| Populate and backfill run temporal boundaries | Valid and required | Comparison alignment, experiment date ranges, calibration staleness, and export summaries all need `run_start_ts_utc` / `run_end_ts_utc`, and they are currently left null. | `backend/app/models/domain.py` defines the fields; `backend/app/api/endpoints/upload.py` never sets them |
| Measurement correction execution surface | Valid and required | `#173`, `#174`, and `#188` assume measurement corrections exist, but there is no measurement mutation endpoint or shared execution service today. | No measurement write endpoint under `backend/app/api/endpoints`; only ingestion creates `Measurement` rows |

### Additional foundation issues that should be created

The follow-up doc’s five additions are necessary but not sufficient. Two more dispatch-blocking foundations are still missing.

#### 1. Metric identity and versioning contract

This should be a parent design/foundation issue before dispatching `#165`, `#166`, and `#168`.

Why it must exist:

- `#165` assumes two metrics can share a display name if qualifiers differ, but the current create path generates `MeasurementType.code` directly from `display_name`.
- CSV ingestion auto-creates metrics in `backend/app/core/csv_processor.py` using stripped column names and no qualifier awareness.
- `#166` and `#188` currently propose competing history/versioning mechanisms.
- `#168` touches canonical units per metric, which also belongs to metric identity.

Required scope:

- define uniqueness rules for metric families, codes, qualifiers, and aliases
- define how auto-created metrics behave when qualifiers are unknown
- choose one metric history model and one version reference strategy
- define whether unit normalization extends `Unit` or supersedes it

#### 2. Canonical measurement read/write contract

This should be a parent design/foundation issue before dispatching `#171`, `#172`, `#173`, `#174`, `#175`, and `#188`.

Why it must exist:

- The repo currently has a staged model: raw -> normalized -> curated.
- Read APIs use curated `Measurement`, but quality work in the issue tree is targeted at `MeasurementNormalized`.
- Curation, correction, invalidation, remap, and audit requirements are split across multiple parent issues without a single authoritative mutation path.
- Comparison and export issues also need a stable answer on whether they read curated, normalized, or a merged service view.

Required scope:

- define the canonical read surface per use case: run detail, comparison, export, quality review
- define the canonical mutation surface for corrections and invalidations
- define how normalized flags propagate to curated reads, if curated remains primary
- define a shared flag/result schema instead of multiple vocabularies

### Foundation issue that must be expanded, not added

The proposed “upload additional data sources into an existing run” issue must explicitly include durable source-file retention and provenance rules.

Why:

- Current uploads delete the persisted file after success.
- `IngestionPipeline.reprocess()` depends on that file path still existing.
- `#184` wants to export original source files.
- Future duplicate detection, assay uploads, and multi-source lineage all depend on stable source-file retention semantics.

## B. Dependency Graph

### True dependency order

This is the dependency order that matches the actual repo, not just the issue docs.

1. `#142` must land first in revised form.
   It is the cleanup step that removes misleading frontend placeholder clients and clarifies what is real.

2. Foundational contract issues must land next.
   This includes runs frontend foundation, identity foundation, upload-to-existing-run plus source-file retention, run temporal boundaries, metric identity/versioning contract, and canonical measurement read/write contract.

3. `#170` should land before any metric history or change-control work.
   A versioning system built on a broken update endpoint will record incomplete snapshots.

4. Low-risk backend hardening can proceed after the cleanup/foundation pass.
   `#152`, `#156`, revised `#162`, and `#164` fit here.

5. Metric-model work comes after the metric contract is locked.
   `#165` -> `#166` -> `#168`, with `#170` already done.

6. Quality and curation work comes after the canonical measurement contract is locked.
   `#172` storage/read contract first, then `#171` rules, then `#173` and `#174`, then `#188`.

7. Comparison backend and frontend come after runs foundation and temporal-boundary work.
   Revised `#175` first, then `#176`, then `#180`, then `#178` and `#179`.

8. Run-detail-dependent domain work comes after the run detail shell exists.
   `#183` before `#182`; `#181`, `#184`, and `#185` also depend on the run detail surface and on upload/run-time foundations.

9. Governance/compliance comes after identity.
   `#186` before `#187` and `#188`; `#139` should be consolidated before or alongside this wave so audit APIs are not duplicated.

10. `#177` should follow metric contract plus correction/curation contract.
    Derived metrics need a clear invalidation/freshness rule once corrections and remaps exist.

### Hidden dependencies the docs still understate or miss

- `#162`, `#181`, and `#184` all depend on durable source-file retention; current uploads delete files after success.
- `#170` is a hidden prerequisite for `#166` and the metric-edit portions of `#188`.
- `#175` cannot be implemented safely until the team decides whether comparison reads curated data, normalized data, or a merged service. The current repo does not support the issue doc’s assumed direct `run_id` access on normalized rows.
- `#176` depends not only on `#175`, but also on the new run temporal-boundary foundation because `run_start_ts_utc` is currently unpopulated.
- `#178`, `#179`, `#180`, `#181`, `#182`, `#183`, `#184`, and `#185` all depend on the missing run detail route.
- `#182` is effectively hard-blocked on `#183` if calibration status is evaluated in run context.
- `#177` should reuse `backend/app/api/endpoints/analysis.py` and `backend/app/core/calculations.py`; otherwise the repo will grow two analytics stacks.
- `#171` / `#172` are blocked on resolving the current quality vocabulary mismatch and the `measurements` quality check constraint issue.
- `#139` hash chaining is blocked on deciding a concurrency-safe insertion model; app-side “use previous row hash” is not safe enough as currently written.

## C. Scope Conflicts And Recommended Resolutions

| Overlap | Recommended resolution | Rationale |
|---|---|---|
| Audit log query APIs in `#139` and `#174` | Keep one authoritative audit query API under `#139`; remove the duplicate API from `#174` and let `#174` depend on it. Use one filter surface: `actor`, `action`, `target_type`, `target_id`, `date_from`, `date_to`, pagination, optional export. | The repo already has a real `AuditLog` model and a security baseline migration. Duplicating the endpoint guarantees drift and merge conflicts with future compliance work. |
| Metric versioning in `#166` vs `#188` | Make `#166` the only metric history mechanism. Keep mutable `MeasurementType` rows plus a `MetricRevision` history table keyed by metric code/id. Rewrite `#188` so change control wraps metric edits in `ChangeRequest` and approval flows, then calls the `#166` revision writer on apply. | This matches the current repo better: metrics are addressed by `code`, the CSV processor auto-creates mutable `MeasurementType` rows, and the live metrics UI already edits metrics directly. |
| Quality storage in `#171` / `#172` | Do not introduce `quality_status` / `quality_reasons` as a second storage scheme. Extend or standardize the existing `measurements_normalized.quality` and `validation_flags` model, then define how that state is exposed through curated reads. | The table already exists and is already populated by the pipeline. Adding parallel columns would create two truth sources immediately. |
| Curation vs correction in `#173` / `#174` / `#188` | Separate “ledger” from “execution.” Use a single correction execution surface for actual data mutation. Let `CurationAction` be the intent/history/audit envelope referencing the executed correction or remap operation. | Today there is no measurement update path at all. If multiple issues each invent their own mutation mechanics, data lineage will fork before compliance features even land. |

### Specific implementation resolution for curation and correction

To make the curation/correction cluster dispatchable, the issue tree should say:

- `mark_invalid` mutates the canonical correction surface and records a `CurationAction`
- `remap_metric` mutates `MetricMapping` plus optionally reprocesses affected curated rows through one service path
- `add_deviation_note` is ledger-only and does not mutate measurement values
- every executable correction produces one audit entry and one lineage record
- reversal semantics operate on the correction service, not just on the curation record row

## D. Agent Readiness Assessment

Ratings:

- `READY`: dispatchable now with current specs
- `NEEDS_REVISION`: spec should be updated before dispatch, but no major foundation is missing
- `BLOCKED`: dispatch should wait for new foundation work or contract decisions

| Issue | Rating | Why |
|---|---|---|
| `#139` Immutable audit log enforcement | NEEDS_REVISION | The repo already has DB-role append-only protection in `0006_security_baseline.py`, so the issue must clarify trigger vs defense-in-depth. Its query API overlaps `#174`, and hash-chain concurrency is not specified safely enough. |
| `#142` API inventory and gap matrix | NEEDS_REVISION | This is close, but it should target the existing `docs/roadmap/phase_0/api-inventory.md` or explicitly supersede it, and the TypeScript placeholder guidance should use `Error`, not `NotImplementedError`. |
| `#152` Rate limiting | READY | `backend/app/core/rate_limit.py` already has env-driven `DATA_LIMIT`, `WRITE_LIMIT`, and `UPLOAD_LIMIT`; the remaining work is an endpoint audit and decorator application. |
| `#156` TLS/HTTPS termination | NEEDS_REVISION | The issue references the wrong compose path (`docker/docker-compose.yml` does not exist) and should align to `docker-compose.prod.yml` / `docker-compose.dev.yml`. |
| `#162` Idempotent reprocessing | NEEDS_REVISION | Checksum storage already exists on `DataSource.checksum`, so the current sub-issue shape duplicates the schema. It also misses the current source-file retention problem and does not define dedup behavior precisely enough. |
| `#164` RunMetric FK fix | READY | This is mostly schema cleanup, and `RunMetric` is not currently on the hot path of any live endpoint or frontend feature. It has low coordination risk compared with the other data-model changes. |
| `#165` Metric qualifier fields | BLOCKED | Qualifiers affect identity, uniqueness, CSV auto-creation, and resolver semantics. Those contracts are not defined yet, so dispatch now would create conflicting implementations. |
| `#166` Metric versioning | BLOCKED | The issue still conflicts with `#188`, and the repo has no agreed answer for whether historical measurements should point to mutable metric rows or versioned definitions. |
| `#168` Unit normalization service | BLOCKED | The repo already has unit conversion fields on `Unit`, and the issue does not yet decide whether it extends or replaces that model. |
| `#170` Fix metrics update endpoint | READY | This is a localized bug fix in a live vertical slice, and the current repo state clearly shows the missing field propagation. |
| `#171` Data quality rules engine | BLOCKED | The flag schema, canonical read surface, and quality vocabulary are still unsettled. The current pipeline and DB constraint mismatch make it unsafe to parallelize rule work yet. |
| `#172` Quality flags on normalized data | BLOCKED | The live schema already has `quality` and `validation_flags` on `measurements_normalized`, so the proposed storage model must be rewritten before implementation. |
| `#173` CurationAction model | BLOCKED | A ledger row alone is not enough; the repo still lacks the underlying correction execution surface and canonical mutation rules that this issue assumes exist. |
| `#174` Curation and audit query APIs | BLOCKED | It depends on `#173`, overlaps `#139` on audit APIs, and still assumes unresolved curation semantics. |
| `#175` Bulk data endpoint | NEEDS_REVISION | This should be dispatchable after a spec rewrite, but the current doc assumes normalized rows are keyed by `run_id` and does not choose the canonical comparison read model. |
| `#176` Time alignment anchors | BLOCKED | It depends on revised `#175` and on the temporal-boundary foundation because `run_start_ts_utc` is not currently populated. |
| `#177` Derived metrics storage | NEEDS_REVISION | The repo already has analysis code for growth/yield/peaks, so this issue should explicitly reuse that logic and define invalidation/freshness triggers before dispatch. |
| `#178` Comparison UI: small multiples | BLOCKED | It depends on `#175`, `#180`, and the new runs frontend foundation. The current runs surface is mock-based and there is no compare route. |
| `#179` Comparison UI: overlay chart | BLOCKED | Same foundation problem as `#178`, plus it depends on shared URL/view state that does not yet exist. |
| `#180` Comparison entry points and routing | BLOCKED | The compare route can be created, but the issue assumes a live runs list and run detail entry points that the repo does not currently have. |
| `#181` Offline assay data | BLOCKED | Assay uploads require attaching data to an existing run and resolving assay time semantics against run boundaries. The current upload flow cannot do that. |
| `#182` Calibration metadata tracking | BLOCKED | Run-context calibration status depends on equipment linkage and a run detail surface. The API naming also still conflicts with the placeholder frontend contract. |
| `#183` Equipment usage linkage | BLOCKED | The parent issue includes a run-detail equipment panel, but the run detail route does not exist. The frontend equipment area is still a placeholder. |
| `#184` Run export bundle | BLOCKED | Exporting original source files is not viable with current upload cleanup behavior, and the issue also assumes a run detail entry point for the UI. |
| `#185` Experiment grouping and campaigns | BLOCKED | The repo has `Experiment` on the backend but `/projects` in the frontend. The naming and DTO contracts need to be locked before dispatch, and the issue also assumes live run surfaces. |
| `#186` RBAC | BLOCKED | There is no user identity layer yet, only API-key actors. Dispatching RBAC now would force agents to invent incompatible identity primitives. |
| `#187` Approval workflows | BLOCKED | Approval requests, approver identity, and e-signature hooks all require the identity foundation and permission model first. |
| `#188` Change control | BLOCKED | It overlaps metric versioning with `#166`, assumes a measurement update path that does not exist, and depends on both identity and correction foundations. |

## E. Risk Assessment

### Highest-risk items

1. Metric identity, qualifiers, and versioning
   This is the hardest-to-undo schema/design choice in the batch because it touches metric creation, CSV auto-resolution, historical lineage, and future change control.

2. Canonical measurement read/write model
   The repo already has raw, normalized, and curated tables. Picking the wrong authoritative read and mutation surfaces will create persistent duplication, API churn, and audit ambiguity.

3. Source-file retention and provenance
   Current uploads delete the uploaded file after success, which undercuts reprocessing, export bundles, and future multi-source workflows. If this is not fixed centrally, multiple issues will build on a broken assumption.

4. Concurrent Alembic migration work
   The issue docs hardcode future revision filenames beyond current head `0010`. Parallel agents producing migrations from that baseline will collide constantly and waste review cycles.

5. Identity transition from API keys to users/roles
   This is a cross-cutting change across backend auth, frontend current-user state, audit trails, approvals, and permission-gated UI. Agent-generated code will conflict unless the principal shape is locked first.

6. Quality vocabulary and constraint mismatch
   The repo already mixes `good|suspect|bad` with `questionable`. If quality work proceeds without fixing this, migrations, validators, and pipeline writes will diverge immediately.

7. Comparison backend contract
   Building comparison on the wrong source table or the wrong response DTO will produce a large frontend/backend rework later because `#175`, `#176`, `#178`, `#179`, and `#180` are tightly coupled.

8. Audit hash-chain implementation
   If hash chaining is implemented naïvely in application code, concurrent inserts will create nondeterministic or broken chains. This is a specialized design that should not be delegated without a precise contract.

### Areas where agent-generated code is most likely to conflict

- `backend/app/models/domain.py`
- `backend/app/api/endpoints/metrics.py`
- `backend/app/services/ingestion_pipeline.py`
- `frontend/src/features/runs/`
- `frontend/src/lib/api/index.ts` and endpoint modules
- new Alembic revisions branching from `0010`

## F. Recommended Implementation Waves

These waves are designed so that work inside a wave is parallelizable once the wave entry criteria are satisfied.

| Wave | Scope | Issues / foundations | Suggested agent count | Exit criteria |
|---|---|---|---|---|
| Wave 0 | Contract lock and missing primitives | Revised `#142`; new runs frontend foundation; new identity foundation; new upload-to-existing-run plus source-file retention foundation; new run temporal-boundary foundation; new metric identity/versioning contract; new canonical measurement read/write contract; new measurement correction execution foundation | 5-6 | Placeholder frontend API surface is cleaned up, live run DTO contract exists, user principal shape is defined, source-file retention is decided, and the metric/measurement contracts are written down concretely enough for parallel dispatch. |
| Wave 1 | Low-risk backend hardening and cleanup | `#152`, revised `#156`, revised `#162`, `#164`, `#170` | 4 | Rate limits are consistently applied, TLS paths are corrected, dedup uses the live checksum/provenance model, `RunMetric` is fixed, and metric updates persist all schema fields. |
| Wave 2 | Metric model stack | `#165`, `#166`, `#168` | 3 | Metric identity, qualifier handling, revision history, and unit normalization all share one coherent contract and one implementation path. |
| Wave 3 | Quality and curation backend | Revised `#172`, `#171`, `#173`, revised `#174` | 4-5 | Quality flags are persisted through one schema, rule outputs are standardized, curation/correction semantics are executable, and audit exposure is no longer duplicated. |
| Wave 4 | Comparison backend and route foundation | Revised `#175`, `#176`, `#180` | 3-4 | Bulk comparison data is available through a stable API, alignment modes work with populated run boundaries, and the compare route owns URL state. |
| Wave 5 | Comparison UI | `#178`, `#179` | 2-3 | Grid and overlay views both run against the real comparison API and preserve shared URL state. |
| Wave 6 | Run-detail domain expansion | `#183`, `#182`, `#181`, `#184`, `#185` | 4-5 | The run detail shell is now the anchor for equipment, calibration, assays, exports, and experiment assignment; projects vs experiments naming is consistent. |
| Wave 7 | Governance, compliance, and derived analytics stabilization | Consolidated `#139`, `#186`, `#187`, `#188`, revised `#177` | 4-5 | Identity-backed permissions, audit query APIs, approvals, change control, and derived-metric persistence all work from the same principal, correction, and lineage model. |

### Recommended sequencing notes

- Start Wave 1 only after Wave 0 locks the contracts. Otherwise even “simple” issues like `#162` and `#170` will be implemented against soon-to-change assumptions.
- `#170` should be completed before Wave 2 begins.
- `#183` should start before `#182` inside Wave 6.
- `#177` can prototype earlier using existing analysis code, but the storage/versioning variant should not be finalized until correction and invalidation hooks are defined.

## Final recommendation

Do not dispatch the current 28-parent issue tree as-is.

The repo is closer to “needs foundation and contract locking” than to “ready for broad parallel coding.” The issue breakdown documents correctly identify many work items, but the live codebase still has a few structural facts that need to be promoted into first-class parent issues:

- the runs frontend is mostly mock-based
- identity does not exist yet
- comparison and quality features do not share a stable source-of-truth contract
- source-file retention is currently incompatible with reprocessing and export goals
- metric identity/versioning is still underdesigned relative to the live metrics stack

Once those foundations are encoded, the remaining tree becomes much safer to parallelize.
