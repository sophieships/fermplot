# FermPlot Issue Breakdown — Sub-Issue Proposals

> **28 open issues** from the fermplot-redesign repo, analyzed and broken into agent-implementable sub-issues.
> Generated 2026-03-21 for Sophie's review before implementation.
>
> **Issue #126** (security: scrub git history) is excluded — pre-existing, separate track.

---

## Table of Contents

| # | Title | Sub-issues | Category |
|---|-------|-----------|----------|
| 139 | Immutable audit log enforcement | 5 | Security / Compliance |
| 142 | API inventory and gap matrix | 2 | Cleanup |
| 152 | Rate limiting (read endpoints) | 2 | Security |
| 156 | TLS/HTTPS termination | 2 | Infrastructure |
| 162 | Idempotent reprocessing (upload dedup) | 2 | Data Integrity |
| 164 | RunMetric FK fix (run_id) | 2 | Schema Cleanup |
| 165 | Metric qualifier fields | 2 | Data Model |
| 166 | Metric versioning | 3 | Data Model |
| 168 | Unit normalization service | 4 | Data Model |
| 170 | Fix metrics update endpoint | 0 | Bug Fix |
| 171 | Data quality rules engine | 6 | Data Quality |
| 172 | Quality flags on normalized data | 3 | Data Quality |
| 173 | CurationAction model | 3 | Data Curation |
| 174 | Curation and audit query APIs | 3 | Data Curation |
| 175 | Bulk data endpoint | 4 | Comparison |
| 176 | Time alignment anchors | 4 | Comparison |
| 177 | Derived metrics storage | 4 | Analytics |
| 178 | Comparison UI — small multiples | 5 | Frontend |
| 179 | Comparison UI — overlay chart | 4 | Frontend |
| 180 | Comparison entry points & routing | 4 | Frontend |
| 181 | Offline assay data model | 5 | Data Model |
| 182 | Calibration metadata tracking | 4 | Equipment |
| 183 | Equipment usage linkage | 4 | Equipment |
| 184 | Run export bundle | 5 | Export |
| 185 | Experiment grouping & campaigns | 5 | Organization |
| 186 | RBAC: roles and permissions | 6 | Auth |
| 187 | Approval workflows & e-signature | 5 | Compliance |
| 188 | Change control for edits | 5 | Compliance |

**Total: ~97 sub-issues across 28 parent issues** (1 issue implementable as-is)

---

## Cross-Issue Dependencies

These are the key ordering constraints across parent issues:

- **#172** (quality flag storage) must land before **#171** (rules engine) can fully integrate
- **#175** (bulk data endpoint) is a hard prerequisite for **#176** (alignment modes) and feeds **#178**/#179 (comparison UI)
- **#173** (curation model) must precede **#174** (curation APIs)
- **#180** (comparison routing) should land early so **#178** and **#179** have a page to live in
- **#186** (RBAC) is a soft prerequisite for **#187** (approval workflows) and **#188** (change control)
- **#183** (equipment) is a soft prerequisite for **#182** (calibration — can use string label as interim)
- **#181** (assay data) is a soft prerequisite for **#184** (export bundle — gracefully skips if missing)

---

## #139 — Immutable audit log enforcement and access trails

**Assessment:** This issue spans five distinct engineering concerns (DB immutability, read-access logging, tamper detection, retention policy, and a query API) that each touch different layers of the stack. Breaking them apart allows independent implementation and review, since each is a meaningful deliverable on its own.

### Sub-issues:

1. **DB-level immutability for audit_logs** — Add a PostgreSQL trigger (or row-security policy) to `audit_logs` that raises an exception on any `UPDATE` or `DELETE` statement. Create an Alembic migration (`backend/alembic/versions/`) that installs the trigger. Files: `backend/alembic/versions/0011_audit_log_immutability.py`, `backend/app/models/domain.py` (verify `AuditLog` model). Acceptance: executing `UPDATE audit_logs SET ...` or `DELETE FROM audit_logs` from any connection raises a database-level error; a test asserts this via `pytest` with `sqlalchemy`.

2. **Access trail logging — record read events on sensitive endpoints** — Instrument data-read endpoints (`backend/app/api/endpoints/data.py`, `runs.py`, `metrics.py`) to emit `AuditLog` entries for read events (actor, action=`READ`, target table/id, timestamp). Add a helper in `backend/app/core/` (e.g., `audit.py`) so endpoints call `log_event(actor, "READ", resource)` without duplicating logic. Files: `backend/app/core/audit.py`, `backend/app/api/endpoints/data.py`, `runs.py`, `metrics.py`. Acceptance: after a `GET /api/runs/{id}` call an `AuditLog` row with `action="READ"` exists for that run.

3. **Hash-chain tamper detection on AuditLog** — Add a `prev_hash` column and `entry_hash` column to `AuditLog`. On insert, compute `entry_hash = sha256(prev_hash + actor + action + target + timestamp)` and store it. A verification utility (CLI script or service method) walks the chain and reports broken links. Files: `backend/app/models/domain.py`, `backend/alembic/versions/0012_audit_log_hash_chain.py`, `backend/app/core/audit.py`. Acceptance: inserting a row correctly populates both columns; manually mutating `entry_hash` in the DB causes the verifier to report a tamper.

4. **Configurable retention and archival policy** — Add `AUDIT_LOG_RETENTION_DAYS` env var. Add a background task (or management CLI command) that archives rows older than the retention threshold to a separate `audit_logs_archive` table (or exports to a flat file) and optionally deletes from the live table. Files: `backend/app/core/audit.py` or `backend/app/tasks/audit_retention.py`, env config. Acceptance: running retention task with `AUDIT_LOG_RETENTION_DAYS=30` moves rows older than 30 days to the archive destination.

5. **Audit log query API** — Add `GET /api/audit-logs` endpoint with query params: `actor`, `action`, `target`, `date_from`, `date_to`, `page`, `page_size`, and a CSV export param. Wire it to a new router. Files: `backend/app/api/endpoints/audit.py`, `backend/app/main.py` (register router), `backend/app/schemas/audit.py`. Acceptance: endpoint returns paginated results, `export=csv` returns a downloadable file, all filter params work correctly.

### Dependencies:
- Sub-issue 2 depends on nothing but benefits from sub-issue 1 being merged first (so writes are immutable before reads are logged).
- Sub-issue 3 depends on sub-issue 2 (shares `audit.py` helper).
- Sub-issue 4 and 5 can be implemented in parallel after sub-issue 1.

---

## #142 — P0-03: API inventory and gap matrix

**Assessment:** This is primarily a documentation and cleanup task, but it has two distinct deliverables — a written inventory/gap document and actual code removal/annotation — which are easier to review separately.

### Sub-issues:

1. **Generate API inventory document** — Enumerate all backend routes (from `backend/app/api/endpoints/`) and all frontend API clients (from `frontend/src/lib/api/endpoints/`) into a markdown table. For each frontend call, mark the corresponding backend endpoint as: `implemented`, `planned`, or `no-backend`. Output: `docs/api-inventory.md`. Acceptance: document exists, covers every exported function in `frontend/src/lib/api/endpoints/` and every FastAPI route in `backend/app/api/endpoints/`, and each entry has a status label.

2. **Remove or quarantine unimplemented frontend endpoint modules** — For each frontend module that references absent backend endpoints (`analytics.ts` → `/analytics/*`, `bioprocess.ts` → `/bioprocess/batches`, `equipment.ts` → `/equipment`): either delete the module if nothing imports it, or replace the function bodies with `throw new NotImplementedError(...)` and add a `// TODO(planned): <tracking issue>` comment. Update `docs/api-inventory.md` entries to `deprecated` or `planned` accordingly. Files: `frontend/src/lib/api/endpoints/analytics.ts`, `bioprocess.ts`, `equipment.ts`. Acceptance: no frontend code calls a non-existent backend endpoint at runtime; each placeholder is clearly labeled.

### Dependencies:
- Sub-issue 2 depends on sub-issue 1 (the inventory document informs which modules to remove or annotate).

---

## #152 — P1-SEC-02: Rate limiting (read endpoints)

**Assessment:** The infrastructure (slowapi) is already in place; this is a targeted decorator-application task. Small enough that it's nearly implementable as-is, but the two sub-issues separate the mechanical code change from the environment-config piece for clean review.

### Sub-issues:

1. **Apply rate limit decorators to all data/read endpoints** — Add `@limiter.limit(DATA_RATE_LIMIT)` (or similar constant, e.g. `"100/minute"`) to every `GET` handler in `backend/app/api/endpoints/data.py`, `runs.py`, `metrics.py`, and any other read-only routers that currently lack a decorator. Reference the existing pattern in upload/write routes. Files: `backend/app/api/endpoints/data.py`, `runs.py`, `metrics.py`, `backend/app/core/rate_limit.py` (add `DATA_LIMIT` constant). Acceptance: hitting a read endpoint more than the configured limit within a minute returns HTTP 429.

2. **Make rate limits configurable per environment** — Ensure the `DATA_LIMIT`, `WRITE_LIMIT`, etc. constants are driven by env vars (e.g., `RATE_LIMIT_DATA`, `RATE_LIMIT_WRITE`) with sane defaults. Document the env vars in `.env.example` or `README`. Files: `backend/app/core/rate_limit.py`, `.env.example`. Acceptance: setting `RATE_LIMIT_DATA=10/minute` in the environment reduces the read endpoint limit to 10/minute without a code change.

### Dependencies:
- Sub-issue 2 can be done in parallel with sub-issue 1, but merging 1 first makes 2 cleaner to review.

---

## #156 — P1-SEC-06: TLS/HTTPS termination

**Assessment:** Nginx config change plus documentation; the two sub-issues are the nginx template itself and the supporting docs, which can be reviewed independently.

### Sub-issues:

1. **Add nginx HTTPS configuration with HTTP→HTTPS redirect** — Update `docker/nginx/nginx.conf` (or add `nginx.conf.prod.template`) with a TLS server block on port 443, cert/key path placeholders (or env-substituted variables), and an HTTP→HTTPS redirect on port 80. Include a commented Let's Encrypt certbot stanza. Ensure dev docker-compose still uses HTTP-only config. Files: `docker/nginx/nginx.conf`, `docker/nginx/nginx.conf.prod.template` (new), `docker/docker-compose.yml` / `docker-compose.prod.yml`. Acceptance: starting the prod compose with cert files in the expected paths serves HTTPS; HTTP requests redirect to HTTPS.

2. **Document TLS options: nginx-terminated vs load-balancer-terminated** — Add a `docs/tls-setup.md` (or section in existing README) covering: (a) self-signed certs for local dev, (b) Let's Encrypt / certbot for nginx-terminated production, (c) passing `X-Forwarded-Proto` when behind an external LB. Files: `docs/tls-setup.md` (new). Acceptance: document exists, covers all three scenarios, and references the nginx config template from sub-issue 1.

### Dependencies:
- Sub-issues are independent; sub-issue 2 references the file created in sub-issue 1, so merge order matters for doc accuracy.

---

## #162 — P2-04: Idempotent reprocessing (upload dedup)

**Assessment:** Reasonably self-contained once scoped to the upload path. The checksum computation and the dedup lookup are tightly coupled, so this is implementable as a single sub-issue, but separating the migration from the application logic makes review cleaner.

### Sub-issues:

1. **Add file checksum column to UploadedFile / DataSource** — Add a `file_checksum` (SHA-256 hex string) column to the `UploadedFile` model in `backend/app/models/domain.py` and create an Alembic migration. Compute and store the checksum when the file is saved to disk in `backend/app/api/endpoints/upload.py`. Files: `backend/app/models/domain.py`, `backend/alembic/versions/0013_uploaded_file_checksum.py`, `backend/app/api/endpoints/upload.py`. Acceptance: after a file upload the `UploadedFile` row has a non-null `file_checksum` matching `sha256(file_bytes)`.

2. **Dedup logic: skip Run/DataSource creation on duplicate checksum** — Before creating a new `Run` and `DataSource` in `upload_file()`, query for an existing `UploadedFile` with the same `file_checksum`. If found, return the existing run/data-source reference and skip pipeline re-execution (or offer to reprocess without creating new records). Include a flag or response field indicating dedup was hit. Files: `backend/app/api/endpoints/upload.py`, `backend/app/services/ingestion_pipeline.py`. Acceptance: uploading the same file twice returns the original run's data without creating a second `Run` or `DataSource` row; uploading a different file creates a new run.

### Dependencies:
- Sub-issue 2 strictly depends on sub-issue 1 (needs the `file_checksum` column to exist).

---

## #164 — P2-06: Fix RunMetric FK to use run_id instead of file_id

**Assessment:** Clear, well-scoped migration + code update. Two sub-issues keep the schema change and the application-layer update reviewable independently.

### Sub-issues:

1. **Alembic migration: add run_id FK, migrate data, drop file_id from RunMetric** — Create a migration that: (a) adds `run_id` FK column to `run_metrics` referencing `runs.id`, (b) backfills `run_id` for existing rows by joining through `uploaded_files` → `data_sources` → `runs`, (c) makes `run_id` NOT NULL, (d) drops the `file_id` column. Update `RunMetric` in `backend/app/models/domain.py`. Files: `backend/alembic/versions/0014_runmetric_use_run_id.py`, `backend/app/models/domain.py`. Acceptance: migration runs cleanly on a DB with existing `RunMetric` rows; `run_metrics` table has `run_id` FK and no `file_id` column.

2. **Update queries and services referencing RunMetric.file_id** — Search all backend code for references to `RunMetric.file_id` or `run_metrics.file_id` and update them to use `run_id`. Update schemas in `backend/app/schemas/` if `file_id` is exposed. Files: `backend/app/api/endpoints/metrics.py`, `backend/app/services/metric_resolver.py`, `backend/app/schemas/metrics.py`, any other files matching a grep for `file_id` within RunMetric context. Acceptance: all tests pass; no remaining references to `RunMetric.file_id` in application code.

### Dependencies:
- Sub-issue 2 depends on sub-issue 1.

---

## #165 — P3-01: Add metric qualifier fields

**Assessment:** Straightforward schema extension — migration + model + schema/API update. Small enough to be done in a single pass, but separating DB from API keeps each diff focused.

### Sub-issues:

1. **Add qualifier columns to MeasurementType and migrate** — Add `method` (varchar), `basis` (varchar), `wavelength` (float, nullable), `assay_type` (varchar, nullable) columns to the `measurement_types` table. Create an Alembic migration. Update the `MeasurementType` SQLAlchemy model in `backend/app/models/domain.py`. Files: `backend/alembic/versions/0015_measurementtype_qualifiers.py`, `backend/app/models/domain.py`. Acceptance: migration runs; new columns are nullable with no defaults; existing rows unaffected.

2. **Expose qualifiers in schemas and API responses** — Add qualifier fields to `MeasurementTypeRead` / `MetricRead` schemas in `backend/app/schemas/` (both read and write/update schemas). Update the metrics endpoint to accept qualifiers on create/update. Files: `backend/app/schemas/metrics.py` (or `bioprocess.py`), `backend/app/api/endpoints/metrics.py`. Acceptance: `GET /api/metrics/{code}` returns qualifier fields; `POST`/`PUT` accepts and persists them; a metric with `method="ELISA"` and one with `method="HPLC"` are distinct but can share `display_name`.

### Dependencies:
- Sub-issue 2 depends on sub-issue 1.

---

## #166 — P3-02: Add metric versioning

**Assessment:** This is the most open-ended issue in this batch — "MetricRevision table or version fields" leaves the design choice open. Breaking it into design-first, then implementation, then API exposure keeps each step reviewable and reversible.

### Sub-issues:

1. **Design and migrate MetricRevision table** — Create a `metric_revisions` table with: `id`, `measurement_type_id` (FK to `measurement_types.id`), `version` (integer, auto-incremented per metric), `changed_by` (actor string), `changed_at` (timestamp), `snapshot` (JSONB — full copy of the metric fields at that version), `change_note` (text, nullable). Add `current_version` integer to `MeasurementType`. Create Alembic migration. Files: `backend/alembic/versions/0016_metric_versioning.py`, `backend/app/models/domain.py`. Acceptance: migration runs; `metric_revisions` table created; `measurement_types.current_version` defaults to 1.

2. **Write revision snapshot on every metric update** — In the metric update endpoint handler, before applying changes, insert a `MetricRevision` row capturing the pre-change state as JSON snapshot, bump `current_version`. Files: `backend/app/api/endpoints/metrics.py`, `backend/app/core/audit.py` (optional shared helper). Acceptance: updating a metric via `PUT /api/metrics/{code}` results in a new row in `metric_revisions` with the previous state; `current_version` increments.

3. **API endpoint for metric history** — Add `GET /api/metrics/{code}/history` returning paginated `MetricRevision` records (version number, changed_at, changed_by, snapshot). Add `version` field to `MetricRead` response schema. Files: `backend/app/api/endpoints/metrics.py`, `backend/app/schemas/metrics.py`. Acceptance: endpoint returns all revision snapshots for a metric ordered by version descending.

### Dependencies:
- Sub-issue 2 depends on sub-issue 1.
- Sub-issue 3 depends on sub-issue 1 (needs table); can be done in parallel with sub-issue 2.

---

## #168 — P3-04: Unit normalization rules and conversion service

**Assessment:** This is the largest greenfield issue — it requires a conversion rule store, a service layer, pipeline integration, and a schema change. Each layer is a distinct engineering concern.

### Sub-issues:

1. **Unit conversion rules table and seed data** — Create a `unit_conversions` table with: `from_unit_id` (FK to `units.id`), `to_unit_id` (FK to `units.id`), `factor` (float), `offset` (float, default 0) for linear conversions `to = from * factor + offset`. Create Alembic migration. Seed common conversions: g/L ↔ mg/L (factor=1000), °C ↔ °F (factor=1.8, offset=32), mmHg ↔ % DO (domain-specific factor, configurable). Files: `backend/alembic/versions/0017_unit_conversions.py`, `backend/app/models/domain.py`, `backend/alembic/seed_unit_conversions.py` (or migration data). Acceptance: table created; seed rows present; a query `SELECT * FROM unit_conversions WHERE from_unit_id=X` returns the correct factor for at least g/L→mg/L and °C→°F.

2. **Unit conversion service** — Add `backend/app/services/unit_converter.py` implementing `convert(value: float, from_unit_id: int, to_unit_id: int, db: Session) -> float`. Handles direct and inverse conversions (using `1/factor` for inverse). Raises `ConversionNotFoundError` if no rule exists. Files: `backend/app/services/unit_converter.py`. Acceptance: unit tests cover forward, inverse, and missing-rule cases.

3. **Persist original value and normalized value in Measurement** — Add `original_value` (float) and `original_unit_id` (FK) columns to `measurements` (or `measurement_normalized`). Create Alembic migration. Files: `backend/alembic/versions/0018_measurement_original_value.py`, `backend/app/models/domain.py`. Acceptance: migration runs; both columns nullable to allow backfill; existing rows unaffected.

4. **Apply unit conversion during ingestion normalization stage** — In `backend/app/services/ingestion_pipeline.py` at the normalization stage (lines ~228-281): before writing a `MeasurementNormalized` row, look up the canonical unit for the `MeasurementType`, call `unit_converter.convert()`, store both original and normalized values. If no conversion rule exists, store as-is and log a warning. Files: `backend/app/services/ingestion_pipeline.py`, `backend/app/services/unit_converter.py`. Acceptance: ingesting a file with temperature in °F produces normalized rows with `value` in °C and `original_value` in °F; ingesting a file already in °C produces identical `value` and `original_value`.

### Dependencies:
- Sub-issue 2 depends on sub-issue 1.
- Sub-issue 3 is independent of sub-issues 1–2.
- Sub-issue 4 depends on sub-issues 1, 2, and 3.

---

## #170 — P3-06: Fix metrics update endpoint to apply all schema fields

**No sub-issues needed — implementable as-is.**

The agent should:
- Open `backend/app/api/endpoints/metrics.py` lines 274–293 and expand the field allowlist to include `default_unit_id`, `molar_mass`, `is_timeseries`, `alternative_names`, `validation_min`, `validation_max` (and any other fields in `MetricUpdate` schema at `backend/app/schemas/metrics.py:96-135`).
- Prefer a pattern like `for field, value in update_data.items(): setattr(metric, field, value)` over a manual allowlist so future schema additions are automatically applied.
- Add or extend tests asserting each previously-ignored field is persisted when provided.
- Acceptance: `PUT /api/metrics/{code}` with `{"molar_mass": 180.16}` results in `molar_mass=180.16` on the returned metric.

---

## #171 — P4-01: Data quality rules engine

**Assessment:** A moderately large backend feature that touches the ingestion pipeline in a non-trivial way. Breaking it into sub-issues keeps each rule type isolated and testable, and separates the engine framework from the individual rule implementations.

### Sub-issues:

1. **Rules engine abstraction and base class** — Define a `QualityRule` abstract base class (or protocol) in `backend/app/core/quality_rules.py` with a standard interface: `apply(measurements: list[MeasurementNormalized], metric_type: MeasurementType) -> list[QualityFlag]`. Include a registry/loader so rules can be selected per metric. Acceptance: base class importable, registry supports registering and retrieving rules by name, no business logic yet.

2. **Rate-of-change spike/drop detection rule** — Implement `RateOfChangeRule` in `backend/app/core/quality_rules.py`. Config params: `max_delta_per_hour` per metric. Flags measurements where the change from the prior point exceeds the configured threshold. Acceptance: unit tests with synthetic spike data; correctly flags sudden jumps and drops; passes clean data without false positives.

3. **Sensor freeze (flatline) detection rule** — Implement `SensorFreezeRule`. Config params: `min_unique_values_in_window`, `window_size`. Scans a rolling window; if values are identical (or within a tiny epsilon) for `window_size` consecutive points, flag as frozen. Acceptance: unit tests; detects 10-point flatlines; ignores legitimately stable readings at stable setpoints only when epsilon is appropriate.

4. **Warm-up artifact detection rule** — Implement `WarmUpRule`. Config params: `warm_up_duration_hours`. Flags all measurements within the first N hours of the run as `warn/warm_up` status, not errors. Acceptance: unit tests; flags initial window; does not flag measurements after warm-up period.

5. **Negative physics / impossible value rule** — Implement `PhysicsRule`. Config params: `hard_min`, `hard_max` per metric (separate from existing `valid_range_min/max` soft bounds). Flag any value outside the physically possible range as `error/impossible_value`. Acceptance: unit tests; correctly flags pH < 0 or DO% > 120; does not interfere with existing range checks.

6. **Wire rules engine into validation pipeline stage** — In `backend/app/services/ingestion_pipeline.py`, replace/augment the current validation stage (lines 293–343) to call each configured rule for the relevant `MeasurementType`. Load rule configs from `MeasurementType` (or a new `QualityRuleConfig` JSON column). Produce `QualityFlag` results and persist them (requires #172 storage). Acceptance: end-to-end ingestion of a CSV with deliberate spikes runs without error; quality flags appear on normalized records; existing min/max checks are preserved.

### Dependencies:
- Sub-issues 1–5 are independent of each other (just need the base class from 1)
- Sub-issue 6 depends on all of 1–5 and on **#172** (storage) being in place

---

## #172 — P4-02: Quality flags on normalized data

**Assessment:** Primarily a schema + migration task with downstream API exposure. Small enough that 3 focused sub-issues cover it cleanly, and each can be merged independently.

### Sub-issues:

1. **DB migration: add quality fields to MeasurementNormalized** — Write Alembic migration. Add columns to `measurement_normalized`: `quality_status VARCHAR(32) DEFAULT 'ok'`, `quality_reasons JSONB DEFAULT '[]'`. Index `quality_status` for filtering. Acceptance: migration applies cleanly; downgrade removes columns; existing rows get default values.

2. **Update SQLAlchemy model and Pydantic schemas** — In `backend/app/models/domain.py`, add `quality_status` and `quality_reasons` to `MeasurementNormalized`. In `backend/app/schemas/` add corresponding fields to the normalized measurement response schema. `quality_reasons` should be typed as `list[dict]` with `rule`, `severity`, and `message` keys. Acceptance: model reflects migration; schema serializes correctly; mypy passes.

3. **Expose quality flags in data retrieval APIs** — In `backend/app/api/endpoints/data.py`, update normalized data endpoints to include `quality_status` and `quality_reasons` in responses. Optionally add a `quality_status` filter query param to allow callers to fetch only flagged records. Acceptance: `GET /api/data/normalized?run_id=X` returns quality fields; filter param works; API docs (OpenAPI) reflect new fields.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 2

---

## #173 — P4-03: CurationAction model and table

**Assessment:** A greenfield model with audit integration — three natural sub-issues: schema/migration, Pydantic schemas, and audit wiring.

### Sub-issues:

1. **CurationAction SQLAlchemy model and Alembic migration** — Create `CurationAction` in `backend/app/models/domain.py` with fields: `id`, `run_id` (FK → runs), `action_type` (enum: `mark_invalid`, `remap_metric`, `add_deviation_note`), `target_type` (e.g., `measurement`, `metric`), `target_id`, `before_value JSONB`, `after_value JSONB`, `note TEXT`, `actor VARCHAR`, `created_at`, `reversed_at NULLABLE`, `reversed_by NULLABLE`. Write Alembic migration. Acceptance: migration applies/reverts cleanly; model importable.

2. **Pydantic schemas for CurationAction** — Add `CurationActionCreate`, `CurationActionResponse`, and `CurationActionList` schemas in `backend/app/schemas/` (new file `curation.py`). Include validation that `before_value`/`after_value` are present for reversible action types. Acceptance: schemas validate correctly; mypy passes; serialization round-trip test passes.

3. **Audit log emission on curation actions** — Implement a helper `emit_audit_log(session, action: CurationAction)` in `backend/app/core/`. Every `CurationAction` insert must write a corresponding `AuditLog` entry with `target_type="curation_action"`, `target_id`, `actor`, and a summary. Acceptance: unit test creates a CurationAction and verifies AuditLog row is created; rollback of CurationAction also rolls back AuditLog (same transaction).

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 1

---

## #174 — P4-04: Curation and audit query APIs

**Assessment:** Two distinct API surfaces (curation endpoints + audit log query), both not started. Separating them keeps each agent task focused and avoids merge conflicts.

### Sub-issues:

1. **POST /api/runs/{run_id}/curations endpoint** — Implement endpoint that accepts `CurationActionCreate` body, validates the run exists, persists the `CurationAction`, emits audit log (via helper from #173-3), returns `CurationActionResponse`. Register the router in `main.py`. Acceptance: can POST a curation action; 404 on bad run_id; AuditLog row created; OpenAPI docs correct.

2. **GET /api/runs/{run_id}/curations endpoint** — Implement with query params: `action_type`, `reversed` (bool), `page`, `page_size`. Returns paginated `CurationActionList`. Acceptance: returns empty list for new runs; filtering by `action_type` works; pagination params honored.

3. **GET /api/audit-logs endpoint** — Implement with filter params: `target_type`, `target_id`, `actor`, `date_from`, `date_to`. Paginated response. Acceptance: returns audit log entries matching filters; date range filtering works; pagination works; at least one integration test.

### Dependencies:
- Sub-issue 1 depends on #173 (model + schema + audit helper)
- Sub-issue 2 depends on sub-issue 1 (same router module)
- Sub-issue 3 is independent (only needs the AuditLog model which already exists)

---

## #175 — Bulk data endpoint for multi-run queries

**Assessment:** A significant new endpoint with performance constraints and structured request/response design. Separating schema definition from query logic from limit enforcement keeps each chunk testable.

### Sub-issues:

1. **Request/response schemas and endpoint stub** — Define `BulkDataRequest` (fields: `run_ids`, `metrics`, `max_points_per_run`, `alignment_mode`) and `BulkDataResponse` (fields: `data: dict`, `truncated: bool`, `warnings: list[str]`) in `backend/app/schemas/`. Create `POST /api/data/bulk` returning a stub. Register route. Acceptance: endpoint is reachable and returns stub; schemas validate; OpenAPI docs show the route.

2. **Core multi-run query logic** — Implement the DB query in a service function `bulk_fetch_timeseries(session, run_ids, metrics, max_points_per_run) -> dict`. Use a single SQL query (or efficient batched query) against `measurement_normalized` joining `measurement_type` on metric code. Apply `max_points_per_run` via row-number windowing or uniform sampling. Return data keyed by `run_id → metric_code → [{time_hours, value}]`. Acceptance: unit tests with fixture data for 3 runs × 2 metrics return correct structure.

3. **Limit enforcement and truncation handling** — Enforce: max 50 `run_ids` (return 400 if exceeded), soft warn at 25, max `max_points_per_run` of 5000 (clamp silently), response size check with `truncated=true` flag when capped at 50 MB. Acceptance: request with 51 run IDs returns 422; request with 30 run IDs includes warning; truncated flag set correctly on large response.

4. **Performance baseline test** — Add a pytest benchmark test that generates synthetic data for 10 runs × 1000 points each and verifies `bulk_fetch_timeseries` completes within 2 seconds. Acceptance: test passes consistently.

### Dependencies:
- Sub-issue 2 depends on 1 (schemas needed)
- Sub-issue 3 depends on 2
- Sub-issue 4 depends on 2
- **#176** (alignment modes) depends on this entire issue

---

## #176 — Time alignment anchor support for multi-run comparison

**Assessment:** Builds directly on #175's bulk endpoint — adds alignment_mode parameter processing. Three modes are distinct enough to implement independently.

### Sub-issues:

1. **Absolute time alignment mode** — In the bulk query service, implement `alignment_mode="absolute"`. Default: return `time_hours` as-is from DB. Ensure `ts_utc` is included in response when absolute mode is active. Acceptance: existing bulk endpoint tests pass unchanged.

2. **Run-start alignment mode** — Implement `alignment_mode="run_start"`. For each run, fetch `run.run_start_ts_utc`, recompute `time_hours = (ts_utc - run_start_ts_utc).total_seconds() / 3600`. Handle runs with null `run_start_ts_utc` by adding a warning. Acceptance: unit test with two runs having different start times produces time-aligned output starting at t=0.

3. **Event-anchor alignment mode** — Implement `alignment_mode="event_anchor"`. Add `anchor_event_type: str` to `BulkDataRequest`. For each run, query `RunEvent` for the matching `event_type`, get its timestamp, compute `time_hours` relative to that event. Handle missing events via `on_missing_anchor` param. Acceptance: unit tests for present event, missing event (warn+include), and missing event (exclude).

4. **Unit tests for alignment edge cases** — Dedicated test module covering: runs spanning midnight (absolute), run with start same as anchor event (zero offset), run with anchor event before start (negative times OK), multiple runs with varying anchor positions. Acceptance: all edge cases pass.

### Dependencies:
- Sub-issues 1–3 each depend on **#175** being complete
- Sub-issue 4 depends on 1, 2, and 3

---

## #177 — Derived metrics storage and versioning

**Assessment:** A complete vertical slice — new DB table, versioning logic, and two API endpoints.

### Sub-issues:

1. **DerivedMetrics model and Alembic migration** — Add `DerivedMetrics` to `backend/app/models/domain.py`: `id`, `run_id` (FK), `metric_id` (FK → measurement_type), `method VARCHAR`, `params JSONB`, `results JSONB`, `computed_at TIMESTAMP`, `version INTEGER DEFAULT 1`, `superseded_by INTEGER NULLABLE FK self-ref`. Write migration. Acceptance: migration applies/reverts; unique constraint on `(run_id, metric_id, method, version)`.

2. **Versioning logic — prevent overwrites** — Implement `store_derived_metric(session, run_id, metric_id, method, params, results)` in `backend/app/services/`. On insert, find current max version, increment, set `superseded_by` chain. Acceptance: unit tests show version increments; prior version has `superseded_by` set; no data deleted.

3. **GET /api/runs/{run_id}/derived-metrics endpoint** — With optional `?method=` and `?latest_only=true` params. Acceptance: returns only latest by default; `latest_only=false` returns full history.

4. **POST /api/runs/{run_id}/derived-metrics/compute endpoint** — Accepting `{method: str, params: dict}`. Implement growth rate as initial real method (linear regression on log-transformed biomass data); other methods return `{"status": "not_implemented"}`. Acceptance: growth rate computation returns result and persists with version.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issues 3 and 4 depend on 2

---

## #178 — Comparison UI — small multiples grid view

**Assessment:** A substantial frontend feature requiring layout, charting, axis sync, and virtualization. Can be built with mock data first before API wiring.

### Sub-issues:

1. **ComparisonGrid component scaffold with mock data** — Create `frontend/src/features/analytics/comparison/ComparisonGrid.tsx`. CSS Grid layout (responsive: 1/2/3 cols). One `ComparisonRunPanel` per run with placeholder ECharts chart. Mock data. Acceptance: grid renders 6 mock runs; responsive breakpoints work.

2. **Per-panel ECharts chart with real data wiring** — Implement `ComparisonRunPanel.tsx` with real ECharts `LineChart`. Accept `runId`, `metrics`, `data` props from bulk API. Show run name as chart title. Acceptance: panel renders real time-series data; loading/error states handled.

3. **Axis synchronization across panels** — Compute shared axis extents across all panels. Provide a "Sync axes" toggle (default: on). Acceptance: all panels show identical axis ranges when sync is on; toggling off lets each auto-scale.

4. **Metric selector for the grid** — Multi-select dropdown listing available metric codes. Acceptance: selecting/deselecting metrics updates all panels; at least 1 metric must remain selected.

5. **Virtualization for 25-run performance** — Wrap grid in virtual list (e.g., `@tanstack/react-virtual`). Acceptance: 25 panels render without freezing; scroll is smooth; off-screen panels unmounted.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 2
- Sub-issue 4 depends on 1
- Sub-issue 5 depends on 1
- Real data wiring depends on **#175**

---

## #179 — Comparison UI — overlay chart with synchronized interactions

**Assessment:** Closely related to #178 but distinct in its ECharts configuration (multiple series on one chart vs. one series per chart).

### Sub-issues:

1. **ComparisonOverlay component — multi-run traces** — Create `frontend/src/features/analytics/comparison/ComparisonOverlay.tsx`. Single ECharts chart with one series per run, distinct colors (≥25 color palette). Acceptance: 5 runs render as 5 distinct colored lines; correct metric label on Y-axis.

2. **Legend with run identification** — Scrollable ECharts legend mapping colors to run names. Click to toggle traces. Acceptance: legend shows all runs; toggling works; scrolls when >10 entries.

3. **Synchronized zoom, pan, and hover crosshair** — Enable ECharts `dataZoom` and `tooltip` with `trigger: "axis"` and `axisPointer: {type: "cross"}`. Acceptance: zoom persists across metric switches; crosshair tooltip lists all run values at cursor.

4. **View mode toggle (overlay ↔ grid)** — Segmented control switching between `ComparisonOverlay` and `ComparisonGrid`. State in page/URL. Acceptance: toggle switches view; run/metric selection preserved across switches.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 1
- Sub-issue 4 depends on 1 and on **#178** (grid must exist)

---

## #180 — Comparison entry points, URL state, and route

**Assessment:** The routing and navigation foundation for the comparison feature — ideally implemented early so #178 and #179 have a page to live in.

### Sub-issues:

1. **Comparison route and page shell** — Create `frontend/src/app/(dashboard)/analytics/compare/page.tsx`. Add "Compare" link to analytics nav/sidebar. Page shell with header and placeholder areas. Acceptance: `/analytics/compare` renders without 404; nav item highlighted.

2. **URL state management** — Implement URL params: `runs` (comma-delimited IDs), `metrics` (comma-delimited codes), `alignment` (`absolute` | `run_start` | `event_anchor`), `anchor_event`, `view` (`overlay` | `grid`). State reads from URL on mount and writes on change. Acceptance: refreshing restores selection; back/forward navigation works.

3. **Run selector with multi-select and search** — `RunSelector.tsx` with text search, multi-select checkboxes, selected count, "Clear all", paginated/virtualized list. Acceptance: can select up to 25 runs; search filters in real-time; syncs to URL state.

4. **"Add to comparison" entry point on run list and detail** — Button/action in run list row and run detail page. Appends run ID to existing comparison URL params and navigates to compare page. Acceptance: clicking from run list appends rather than replaces; navigation goes to compare page.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 2
- Sub-issue 4 depends on 1 and 2

---

## #181 — Offline assay data model and ingestion

**Assessment:** A substantial full-stack feature requiring new database models, migration, pipeline changes, API endpoints, and frontend UI. Breaking by layer allows data model work to unblock downstream agent tasks.

### Sub-issues:

1. **Assay data models and migration** — Create SQLAlchemy models for: `AssayType` (name, unit, detection_method), `AssayMethod` (instrument, protocol, dilution_factor, operator), and `AssayResult` (run_id FK, sample_time_hours, assay_type_id FK, assay_method_id FK, value, value_unit, notes). Write Alembic migration. Acceptance: migration applies cleanly, tables exist with correct FK constraints.

2. **Assay CRUD API endpoints** — Add `backend/app/api/endpoints/assays.py` with full CRUD: assay types, methods, and results per run. Wire into `main.py`. Acceptance: all endpoints return correct status codes, data persists.

3. **CSV ingestion for assay data** — Extend `backend/app/services/ingestion_pipeline.py` to detect and handle assay CSV files. Define expected CSV format. Parse and persist as `AssayResult` records. Acceptance: uploading a conformant assay CSV produces `AssayResult` rows linked to the run.

4. **Frontend: manual assay entry UI** — Add "Assay Results" tab on run detail page with entry form and results table. Wire to API. Acceptance: user can submit form, result appears in table, form validates required fields.

5. **Frontend: assay data on run charts** — Overlay assay data points as scatter markers on time-series chart at correct timestamps. Acceptance: assay points render at correct timestamps, tooltip shows type/value/method.

### Dependencies:
- Sub-issues 2, 3 depend on 1
- Sub-issues 4, 5 depend on 2
- Sub-issue 5 has a soft dependency on 4

---

## #182 — Instrument calibration metadata tracking

**Assessment:** Moderately complex — new model, CRUD API, and two frontend concerns (status display + stale warnings).

### Sub-issues:

1. **Calibration record model and migration** — Add `CalibrationRecord` model: `id`, `instrument_id` (varchar label or FK to Equipment if #183 is done), `calibration_timestamp`, `calibrated_by`, `method`, `coefficients JSONB`, `valid_until`, `notes`, `created_at`. Acceptance: migration applies cleanly.

2. **Calibration record API endpoints** — CRUD endpoints: `POST /calibrations`, `GET /calibrations/{id}`, `GET /calibrations?instrument_id=&before=&after=`, `DELETE /calibrations/{id}`. Acceptance: CRUD works, list filters by instrument and date range.

3. **Calibration status on run detail view** — Add `GET /runs/{run_id}/calibration-status` endpoint. Frontend: display status badges per instrument. Acceptance: shows "OK", "Stale" (>24h gap), or "Missing" per instrument.

4. **Stale/missing calibration warning banner** — Dismissible banner on run detail page when any instrument has stale/missing calibration. Acceptance: banner appears when appropriate; dismissible per session.

### Dependencies:
- Sub-issues 2, 3, 4 depend on 1
- Sub-issue 4 depends on 3
- Soft integration dependency on #183 for equipment IDs

---

## #183 — Equipment usage linkage to runs

**Assessment:** Currently the equipment feature in the frontend is a placeholder. Requires a new model and junction table, full CRUD API, and two frontend views.

### Sub-issues:

1. **Equipment model and run-equipment junction table + migration** — `Equipment` model (name, type, serial_number, manufacturer, location, status, notes). `RunEquipment` association table (run_id, equipment_id, role, attached_at, detached_at). Acceptance: migration clean, both tables exist with correct PKs/FKs.

2. **Equipment CRUD API and run-linkage endpoints** — Full CRUD for equipment + link/unlink endpoints for runs + run history per equipment. Wire into `main.py`. Acceptance: CRUD works, linkage creates/deletes junction rows, history returns paginated runs.

3. **Frontend: run detail equipment panel** — Equipment list on run detail view with link/unlink via modal with equipment search. Acceptance: list renders, user can link/unlink equipment.

4. **Frontend: equipment detail and run history view** — Build out `frontend/src/features/equipment/` (currently placeholder). Equipment list page + detail page with run history. Acceptance: list renders, detail shows run history with links.

### Dependencies:
- Sub-issues 2, 3, 4 depend on 1
- Sub-issue 3 depends on 2
- Sub-issue 4 depends on 2

---

## #184 — Run export bundle ("everything for run X")

**Assessment:** A single new backend endpoint with ZIP streaming, plus frontend trigger. Main risks are size/streaming and CSV sanitization.

### Sub-issues:

1. **Core export endpoint with ZIP generation** — `GET /runs/{run_id}/export` using `zipfile` + `StreamingResponse`. Include: `measurements.csv`, `run_metadata.json`, `events.csv`, `audit_trail.csv`. Acceptance: returns `application/zip` with correct files and data.

2. **Additional bundle components: assay results and source files** — Extend to include `assay_results.csv` (graceful skip if #181 not done) and original uploaded files in `source_files/` subdirectory. Acceptance: ZIP includes assay CSV when data exists, source files included, no 500 on missing data.

3. **Component selection via query parameters** — `?include=measurements,metadata,...` param (defaults to all). Acceptance: partial exports work; invalid component names ignored.

4. **CSV formula injection mitigation** — Sanitization helper that prefixes cells starting with `=`, `+`, `-`, `@` with a single quote. Unit tests. Acceptance: no exported CSV cell starts with a formula-triggering character.

5. **Frontend: export UI** — Export button on run detail page → modal with component checkboxes → file download. Acceptance: modal opens, file downloads, loading state shown.

### Dependencies:
- Sub-issue 2 depends on 1
- Sub-issue 3 depends on 1
- Sub-issue 4 is independent
- Sub-issue 5 depends on 1 and 3
- Sub-issue 2 soft-depends on #181

---

## #185 — Experiment grouping and campaign views

**Assessment:** The `Experiment` model already exists in `domain.py`. This is primarily API enhancements + frontend build-out.

### Sub-issues:

1. **Backend: experiment list and aggregate metrics API** — Add/extend experiment endpoints: list (with run_count, status_summary), detail, CRUD. Add `GET /experiments/{id}/metrics` for aggregate stats (mean, min, max per metric across child runs). Acceptance: aggregate metrics compute correctly; empty experiment returns empty metrics.

2. **Backend: run-experiment assignment endpoint** — `POST /experiments/{id}/runs/{run_id}` and `DELETE /experiments/{id}/runs/{run_id}` to assign/remove runs. Acceptance: assignment updates `Run.experiment_id`, removal sets null.

3. **Frontend: experiment list page** — Build out the projects page with experiment cards/table showing name, run count, date range, status. Acceptance: page renders, handles empty state.

4. **Frontend: experiment detail page** — Experiment metadata, filterable runs table, aggregate metrics summary panel. Acceptance: runs table filters by status/date, clicking a run navigates to run detail.

5. **Frontend: create experiment and assign/reassign runs** — "New Experiment" button with modal. "Assign to Experiment" dropdown on run list and detail pages. Acceptance: experiment creates and appears, runs can be assigned/reassigned.

### Dependencies:
- Sub-issues 3, 4, 5 depend on 1
- Sub-issue 5 depends on 2
- Sub-issues 3 and 4 can be done in parallel

---

## #186 — RBAC: roles and permission checks

**Assessment:** High complexity — touches the entire API surface. Must be broken up carefully; auth middleware must land first.

### Sub-issues:

1. **Role and permission models and migration** — `Role`, `Permission`, `RolePermission`, `UserRole` models. Seed initial roles (Admin, Scientist, Viewer, Operator) with permission sets. Acceptance: migration clean, roles seeded.

2. **Permission check middleware and decorator** — Extend `backend/app/core/auth.py` with `require_permission(resource, action)` and `require_role(*role_names)` FastAPI dependencies. Acceptance: raises 403 for unauthorized, passes for authorized; unit tests cover all roles.

3. **Apply permission checks to all protected endpoints** — Audit all endpoints, add `require_permission` dependencies. Document permission matrix in `backend/docs/permissions.md`. Acceptance: 403 for unauthorized writes/admin ops, 200 for authorized roles.

4. **Role management API (admin only)** — CRUD for roles + user-role assignment endpoints. Admin-only gated. Acceptance: non-admin gets 403, admin can assign/revoke roles.

5. **Frontend: role assignment UI** — Build team management page. User list with roles, admin can assign/remove. Acceptance: admin sees controls, non-admin sees read-only.

6. **Integration tests: all role/permission combinations** — Parameterized tests covering all four roles against key endpoints. Acceptance: all 403 and 200 cases pass.

### Dependencies:
- All depend on 1
- Sub-issues 3, 4 depend on 2
- Sub-issue 5 depends on 4
- Sub-issue 6 depends on 2 and 3

---

## #187 — Approval workflows and e-signature hooks

**Assessment:** Complex feature requiring a workflow model, rules engine, API flows, e-signature interface, and frontend interception.

### Sub-issues:

1. **Approval request model and migration** — `ApprovalRequest` model: `id`, `action_type`, `action_payload JSONB`, `requester_id`, `approver_ids JSONB`, `status`, timestamps, `run_id` nullable FK. Acceptance: migration clean, model importable.

2. **Configurable approval rules engine** — `backend/app/services/approval_rules.py` with YAML config (`backend/app/core/approval_config.yaml`). Maps `action_type → ApprovalRule(required_approver_roles, min_approvers)`. Acceptance: rules load from YAML; `requires_approval` returns correct bool per action type.

3. **Approval workflow API endpoints** — `POST /approvals`, `GET /approvals/{id}`, `GET /approvals?status=&action_type=`, `POST /approvals/{id}/approve`, `POST /approvals/{id}/reject`, `DELETE /approvals/{id}`. All actions to AuditLog. Acceptance: full workflow works end-to-end, 403 if non-approver tries to approve.

4. **E-signature hook interface** — Abstract `ESignatureProvider` class with `NoOpESignatureProvider` (default) and stub `DocuSignProvider`. `ESIGNATURE_PROVIDER` env var. Documentation in `backend/docs/esignature.md`. Acceptance: NoOp works end-to-end, DocuSign raises NotImplementedError.

5. **Frontend: approval request and status UI** — Intercept approval-required actions with modal. "Approvals" nav badge. Approvals list page with approve/reject buttons. Acceptance: intercepted actions show modal, approvals page works.

### Dependencies:
- Sub-issues 2, 3 depend on 1
- Sub-issue 3 depends on 2
- Sub-issue 4 is mostly independent but integrates with 3
- Sub-issue 5 depends on 3

---

## #188 — Change control for metric and data edits

**Assessment:** High complexity — introduces versioning, change requests, data correction tracking, and a dashboard. Soft dependencies on #186 (RBAC) and #187 (approval workflows).

### Sub-issues:

1. **Change request and metric version history models + migration** — `ChangeRequest` model (entity_type, entity_id, proposed_change JSONB, justification, impact_assessment, requester_id, status). `MetricVersion` model (metric_id FK, version_number, previous/new value JSONB, changed_by, change_request_id nullable FK, diff JSONB). Acceptance: migration clean, both models importable.

2. **Metric edit versioning** — Modify metric update endpoint so every edit creates a `MetricVersion` row with auto-incremented version, before/after values, computed diff. Add `GET /metrics/{id}/versions` endpoint. Acceptance: each update increments version, history endpoint returns ordered versions with diffs.

3. **Data correction tracking** — `DataCorrection` model (measurement_id FK, original_value, corrected_value, reason_code enum, justification, corrected_by, corrected_at). Modify measurement update path to require correction record. Add `GET /runs/{run_id}/corrections` and `GET /measurements/{id}/corrections`. Acceptance: edits create correction rows, reason code required, endpoints return history.

4. **Change approval workflow integration** — Wire `ChangeRequest` into approval system: if action requires approval (via #187's rules engine), auto-create `ApprovalRequest`. On approval, apply change. On rejection, mark rejected. Orchestrate via `backend/app/services/change_control.py`. Acceptance: change request triggers approval when configured, approved changes applied, rejected changes leave entity unchanged. Can stub `requires_approval` with hardcoded `True` if #187 not yet merged.

5. **Frontend: change control dashboard** — `frontend/src/app/(dashboard)/change-control/page.tsx` with Pending/Approved/Rejected tabs. Each row shows entity, proposed change summary, requester, date, status. Expandable detail with before/after diff. Acceptance: dashboard loads, filters by tab, diff is human-readable, pagination works.

### Dependencies:
- Sub-issues 2, 3 depend on 1
- Sub-issue 4 depends on 2 and 3; soft dependency on #187
- Sub-issue 5 depends on 4
- Sub-issues 2 and 3 can be done in parallel
