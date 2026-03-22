# FermPlot Issue Breakdown Review

Reviewed against:
- `fermplot-issue-breakdown.md`
- Actual repo structure at `~/repos/fermplot-redesign`

This review is focused on conflicts, hidden dependencies, overlaps, naming drift, weak acceptance criteria, ordering problems, feasibility risks, and path plausibility.

## Migration Number Conflicts

- No direct duplicate Alembic revision numbers were found in the hardcoded filenames:
  - `#139-1` → `0011_audit_log_immutability.py`
  - `#139-3` → `0012_audit_log_hash_chain.py`
  - `#162-1` → `0013_uploaded_file_checksum.py`
  - `#164-1` → `0014_runmetric_use_run_id.py`
  - `#165-1` → `0015_measurementtype_qualifiers.py`
  - `#166-1` → `0016_metric_versioning.py`
  - `#168-1` → `0017_unit_conversions.py`
  - `#168-3` → `0018_measurement_original_value.py`

- Current repo state makes those numbers plausible today: the repo already has migrations through `0010_ingestion_job_actor.py`.

- The larger issue is concurrency, not duplication: these numbers are hardcoded across independent sub-issues. If any unrelated migration lands first, every later hardcoded filename will need renumbering/rebasing. This matters because the document is explicitly decomposing work for parallel agent implementation.

- Several later migration-producing sub-issues do not reserve filenames at all (`#172-1`, `#173-1`, `#177-1`, `#181-1`, `#182-1`, `#183-1`, `#186-1`, `#187-1`, `#188-1`). So even without direct duplicates in this document, migration allocation is still unresolved for much of the batch.

## Cross-Issue Dependency Gaps

- `#165-2` depends on more than `#165-1`. Its acceptance says two metrics may share `display_name` if qualifiers differ, but the current create path generates metric `code` from `display_name`. Without changing code generation or uniqueness rules, that acceptance is not achievable.

- `#171-6` depends on `#172`, but it also depends on a shared quality-result contract that is not defined anywhere. `#171` uses `QualityFlag`; `#172` only adds columns on normalized measurements. There is no agreed model/enum/shape tying those together.

- `#171-6` says rule configs come from `MeasurementType` or a new `QualityRuleConfig` JSON column. No sub-issue creates that column or otherwise defines where rule configuration lives.

- `#175-2` and all of `#176-1/2/3` implicitly assume normalized measurements are directly keyed by `run_id`. In the actual repo, `MeasurementNormalized` stores `data_source_id`, not `run_id`. These tasks need an explicit join through `DataSource` or a schema change.

- `#176-3` relies on request fields that are not part of `#175-1`'s request schema: `anchor_event_type` and `on_missing_anchor`. The dependency on `#175` should include an extensible request contract or `#176` will have to reopen/reshape `BulkDataRequest`.

- `#178-2/3/4` and `#179-4` depend not just on `#175`, but also on `#180-1/2` for page shell and URL state ownership. The document mentions that at the parent level, but the sub-issue dependency lists do not.

- `#180-4`, `#181-4/5`, `#182-3/4`, `#183-3`, `#184-5`, and `#185-5` all assume a run detail page exists. The current frontend only has `frontend/src/app/(dashboard)/runs/page.tsx`; there is no `runs/[id]/page.tsx`. A precursor route/page issue is missing.

- `#182-3` and `#182-4` are described as soft-depending on `#183`, but `GET /runs/{run_id}/calibration-status` cannot know which instruments to evaluate without run-equipment linkage or another explicit source of truth. That is effectively a hard dependency on `#183` or on a new run-to-instrument mapping spec.

- `#186` is treated as a soft prerequisite for `#187` and `#188`, but the current backend auth layer returns only an API-key-derived `actor` string. `#187` and `#188` both require real user identity primitives, not just optional RBAC polish.

## Scope Overlaps

- Exact duplicate endpoint:
  - `#139-5` and `#174-3` both define `GET /api/audit-logs`.
  - They also propose different filter surfaces for the same endpoint.

- Duplicate metric history/versioning system:
  - `#166-1/2/3` introduces `metric_revisions`, `current_version`, and `GET /api/metrics/{code}/history`.
  - `#188-1/2` introduces `MetricVersion` and `GET /metrics/{id}/versions`.
  - These are competing implementations of the same concern.

- Overlapping edit-tracking scope:
  - `#173/#174` define curation actions with before/after values, actor, and audit trail.
  - `#188-3` defines `DataCorrection` plus measurement edit history.
  - The document never draws a clean line between curation, correction, and change control.

- `#172` adds new quality storage even though the current `MeasurementNormalized` model already has `quality` and `validation_flags`. That overlaps with existing fields and likely with `#171`'s intended persistence path.

- `#152-2` appears stale relative to the repo. `backend/app/core/rate_limit.py` already drives `DATA_LIMIT`, `WRITE_LIMIT`, and `UPLOAD_LIMIT` from env vars. This sub-issue may already be satisfied.

## Inconsistent Naming

- Table/model name drift:
  - `#172-1` uses `measurement_normalized`; actual table is `measurements_normalized`.
  - `#175-2` says join `measurement_type`; actual table/model is `measurement_types` / `MeasurementType`.
  - `#177-1` says FK to `measurement_type`; actual table is `measurement_types`.
  - `#168-3` uses `measurement_normalized`; actual table is plural.

- Quality naming drift:
  - Current repo: `quality`, `validation_flags`.
  - Proposed: `quality_status`, `quality_reasons`, `QualityFlag`.
  - `#171` and `#172` should converge on one vocabulary.

- Metric history naming drift:
  - `#166` uses `MetricRevision` / `metric_revisions`.
  - `#188` uses `MetricVersion`.

- Audit log filter naming drift:
  - `#139-5` filters by `actor`, `action`, `target`.
  - `#174-3` filters by `target_type`, `target_id`, `actor`.

- Calibration/equipment API naming drift:
  - Existing frontend placeholder API uses `/equipment/{id}/calibration`.
  - `#182` proposes top-level `/calibrations`.
  - If both remain, the frontend and backend will diverge.

- Run vs batch naming drift:
  - Existing placeholder frontend analytics/bioprocess clients still use `batchId`/`batchIds`.
  - `#175/#176/#178/#179/#180` use `run_id`/`run_ids`.
  - The proposal should explicitly say whether comparison is run-based only and whether `#142` will retire the older batch-oriented placeholder clients.

- API prefix drift:
  - Some issues use `/api/...` (`#139`, `#174`, `#175`, `#177`).
  - Others omit `/api` (`#182`, `#184`, `#185`, `#187`, `#188`).
  - The actual app mounts routers under `/api`, so the document should use one convention consistently.

- `#177-1` names the model `DerivedMetrics`, while the current ORM naming style is singular (`Run`, `RunEvent`, `DataSource`, `MeasurementNormalized`). `DerivedMetric` would fit the repo better.

## Missing Or Weak Acceptance Criteria

- `#139-4`: acceptance says rows are moved to “the archive destination” but does not decide between archive table vs flat file. Those are different implementations and test plans.

- `#171-1`: acceptance only proves the base class and registry import. It does not lock the output contract that downstream rules and storage depend on.

- `#171-6`: “quality flags appear on normalized records” is too vague while the storage model is still unresolved.

- `#175-1`: “endpoint returns stub” is too weak for a foundational API that other issues depend on. It should lock request shape, response shape, and error behavior.

- `#176-3`: `on_missing_anchor` is referenced in acceptance but never defined in the schema or with allowed values.

- `#181-3`: “Define expected CSV format” is not an acceptance criterion. The format needs to be specified concretely enough for parser and fixture tests.

- `#186-1`: roles are seeded, but the proposal does not define the permission matrix. Later permission checks cannot be verified deterministically without that.

- `#187-4`: “NoOp works end-to-end” is vague unless the exact integration point and persisted e-signature evidence are defined.

- `#188-4`: allowing a hardcoded `requires_approval=True` fallback changes system behavior materially and is not equivalent to the intended rules-engine integration.

## Ordering Problems

- `#139-3` is not really ready to implement until the final audit write path is stable. Hash chaining depends on deterministic insert ordering and concurrency behavior, not just on the existence of `audit.py`.

- `#165-2` looks like a simple schema/API exposure task, but its acceptance depends on create/update semantics and uniqueness rules. It is not actually independent of the metric creation path.

- `#171` says sub-issues `1-5` are independent once the base class exists, but they all depend on the unresolved quality-result contract. Implementing them in parallel now is likely to produce incompatible outputs.

- `#178` and `#179` are not cleanly separable from `#180-2` if URL state is supposed to persist run/metric/alignment/view selection. Otherwise each task can invent its own state shape.

- `#166-2` and `#188-2` both mutate `backend/app/api/endpoints/metrics.py`. Even if both survive conceptually, they need a single ordering/merge plan or they will collide immediately.

## Feasibility And Underspecification

- `#139-3` hash-chain design is underspecified for concurrent inserts. “Use previous row’s hash” needs transaction/locking rules or a DB-side implementation, otherwise parallel inserts can produce nondeterministic or broken chains.

- `#139-2` read-event logging needs an exclusion rule or it risks self-generated noise and possible recursion when audit-log read endpoints themselves are accessed.

- `#142-2` suggests `throw new NotImplementedError(...)` in TypeScript. There is no built-in `NotImplementedError` in TS/JS. This should be a normal `Error` or a project-defined custom error.

- `#162-2` dedup policy is underspecified. Same file bytes with different mapping choices or an explicit “reprocess anyway” intent may still need a new ingestion job. The proposed behavior needs a concrete request flag and response contract.

- `#164-1` backfill assumes a unique `uploaded_files -> data_sources -> runs` path. The current schema does not document `uploaded_file_id` uniqueness on `data_sources`, so the migration needs deterministic tie-breaking or a precondition check.

- `#168-2` contains a math bug: inverse conversion cannot be implemented as `1/factor` when `offset != 0` (for example, °F and °C).

- `#168-1` proposes seeding `mmHg ↔ % DO` as a generic linear conversion. That is scientifically dubious because dissolved oxygen percent is not a simple fixed-factor transform across conditions.

- `#175-3` is internally inconsistent: the text says “return 400 if exceeded,” but the acceptance says a 51-run request returns 422.

- `#175-3` response truncation at 50 MB is underspecified. Without deterministic truncation order, clients cannot reason about what data was dropped.

- `#177-4` growth-rate computation needs a canonical biomass series or an explicit input metric. The proposal does not say how the service finds the right normalized data.

- `#181-3` assay CSV detection is too open-ended. Agents will likely invent incompatible filename/header heuristics unless a concrete format contract is added.

- `#186/#187/#188` all assume user IDs, role assignments, and approver identities, but the current backend auth layer has no `User` model and authenticates to an `actor` string. These issues need identity scope, not just RBAC tables.

- `#188-3` says “modify measurement update path,” but there is no existing measurement update endpoint in the current backend. That path must be created or explicitly identified first.

## File Path And Repo-Structure Issues

- Validated against `~/repos/fermplot-redesign`.

- `#156-1` references `docker/docker-compose.yml`, but the repo does not have that file. It has:
  - `docker-compose.prod.yml`
  - `docker-compose.dev.yml`
  - `docker-compose.base.yml`

- `#142-1` proposes `docs/api-inventory.md`, but the repo already has `docs/roadmap/phase_0/api-inventory.md`. Creating a second inventory doc risks divergence unless the new location is deliberate.

- `#181-4`, `#181-5`, `#182-3`, `#182-4`, `#183-3`, `#184-5`, `#185-5`, and `#180-4` all refer to run-detail-page work without naming a file path. The current frontend has no `frontend/src/app/(dashboard)/runs/[id]/page.tsx`.

- `#183-4` is plausible: `frontend/src/features/equipment/` already exists and currently contains `equipment-view.tsx`.

- `#168-1` suggests `backend/alembic/seed_unit_conversions.py`. That is not a current repo convention. The repo’s established pattern is versioned Alembic files under `backend/alembic/versions/`.

- `#174-1` says “register the router in `main.py`” while other items use `backend/app/main.py`. Use the full path consistently to avoid ambiguity.

## Highest-Priority Revisions Before Dispatch

- Merge `#139-5` and `#174-3` into one audit-log query API design.
- Choose one metric-history design across `#166` and `#188`.
- Decide whether quality storage extends existing `quality`/`validation_flags` or introduces a new model; then rewrite `#171/#172` around that.
- Add explicit identity/user prerequisites for `#186/#187/#188`.
- Add a dedicated run-detail-page foundation issue, or rewrite all run-detail-dependent frontend tasks to target concrete files.
- Fix path/name errors (`measurements_normalized`, `measurement_types`, `docker-compose.prod.yml`, TS `Error` instead of `NotImplementedError`).
