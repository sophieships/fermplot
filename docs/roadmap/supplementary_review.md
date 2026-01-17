# Supplementary Review Findings

**Date:** 2026-01-16
**Purpose:** Document additional findings beyond `unified_review.md` for validation by other agents.

This document supplements `docs/roadmap/unified_review.md` with findings, questions, and recommendations not covered in that review. All claims include evidence with file paths and line numbers for validation.

---

## 1. Open Design Questions Requiring Decisions

The unified review identifies issues but doesn't enumerate decisions that block implementation. These 4 questions need resolution before Phase 1:

### 1.1 Run vs Experiment Structure

**Question:** Should the system use a single Run entity or a parent Experiment + child Run hierarchy?

**Evidence of ambiguity:**
- `docs/roadmap/phase_0/PLAN.md:56-57` lists both options:
  ```
  - Option A: Run-only model with experiment metadata.
  - Option B: Experiment parent + Run child (recommended).
  ```
- `docs/roadmap/phase_0/domain-contract.md:8-12` defines both but says Experiment is "Optional for MVP":
  ```
  Experiment:
  - A design or campaign umbrella that groups runs with a common objective.
  - Examples: DOE matrix, clone selection campaign, process development study.
  - Optional for MVP, but recommended for scale.
  ```

**Impact:** Schema design in Phase 1. If Experiment is optional, the `experiment_id` foreign key on Run must be nullable.

**Recommendation:** Confirm Option B with nullable `experiment_id` for MVP.

---

### 1.2 Legacy Data ts_utc Handling

**Question:** For existing measurements that only have `time_hours`, should `ts_utc` be:
- (A) NULL, accepting that absolute time is unrecoverable, or
- (B) Computed as `run_start_ts_utc + time_hours`, creating synthetic timestamps?

**Evidence:**
- `docs/roadmap/phase_1/PLAN.md:30` says only "Populate ts_utc when possible" without defining logic
- Current measurements have only `time_hours`: `backend/app/models/domain.py:345`
- `docs/roadmap/phase_0/time-model.md:14` requires `ts_utc` as "authoritative measurement time"

**Impact:** Data integrity and traceability. Option B creates synthetic timestamps that may mislead users about provenance.

**Recommendation:** Use Option A (NULL) with clear documentation. Add a `time_authority` field to indicate whether ts_utc is authoritative or derived.

---

### 1.3 Metric Approval Workflow Scope

**Question:** What happens to data uploaded against unreviewed metrics (`is_reviewed=False`)?

**Evidence:**
- Auto-created metrics are marked `is_reviewed=False`: `backend/app/core/csv_processor.py:279`
- `docs/roadmap/phase_3/PLAN.md` mentions "review workflow" but doesn't specify data visibility rules
- No current enforcement prevents querying unreviewed metric data

**Options:**
- (A) Data visible but flagged in UI
- (B) Data hidden until metric is reviewed
- (C) Data visible with no distinction

**Impact:** User experience and data governance. Scientists may not realize they're viewing data mapped to unreviewed metrics.

**Recommendation:** Option A - visible but flagged. Add `is_reviewed` to API response metadata.

---

### 1.4 Phase 5 Performance Targets

**Question:** What are the concrete performance requirements for multi-run comparison?

**Evidence:**
- `docs/roadmap/phase_5/PLAN.md:10` mentions "20+ run comparisons" without metrics
- No latency budget, max payload size, or points-per-run limit specified
- `docs/FEATURE_ROADMAP.md` mentions "virtualized" rendering but no backend constraints

**Required specifications:**
- Max runs per comparison request
- Target response latency (e.g., <2s for 20 runs)
- Max data points per run (e.g., 10,000)
- Interpolation grid density

**Impact:** API design, database indexing strategy, and frontend virtualization requirements.

**Recommendation:** Add performance specification section to Phase 5 PLAN.md before implementation.

---

## 2. Implicit Assumptions Not Documented

The roadmap makes assumptions that should be explicit for implementers:

### 2.1 Phase 0 is Documentation-Only

**Assumption:** Phase 0 produces only documentation, no code changes.

**Evidence:**
- `docs/roadmap/phase_0/PLAN.md:4-6`:
  ```
  This phase is documentation, decisions, and contract alignment;
  it does not require new features yet, but it may require minor
  refactors to avoid divergence.
  ```
- Exit criteria are all documentation deliverables: `docs/roadmap/phase_0/PLAN.md:104-110`

**Exception:** "minor refactors" mentioned but not scoped. Could include marking placeholder endpoints.

---

### 2.2 Migrations are Forward-Only

**Assumption:** Database migrations do not have rollback scripts; recovery is via backup restore.

**Evidence:**
- No `downgrade()` functions visible in migration files
- `docs/roadmap/phase_1/PLAN.md` mentions backfill but no rollback procedure
- Alembic supports downgrades but they're not required

**Impact:** Phase 1 migration is high-risk without tested rollback. Recommend backup before migration.

---

### 2.3 Single-Tenant Deployment

**Assumption:** No multi-organization data isolation in MVP or Phase 7.

**Evidence:**
- `docs/roadmap/phase_7/PLAN.md` covers RBAC but no organization/tenant model
- No `organization_id` or `tenant_id` in any model: `backend/app/models/domain.py`
- `docs/roadmap/phase_0/domain-contract.md` mentions "Organization, Site, Facility" as future

**Impact:** Multi-tenant SaaS deployment would require schema changes post-Phase 7.

---

### 2.4 Synchronous Ingestion for MVP

**Assumption:** File upload and processing are synchronous; no background job queue.

**Evidence:**
- Upload endpoint processes inline: `backend/app/api/endpoints/upload.py:89-90`
  ```python
  processor = CSVProcessor(db)
  result = processor.process_file(str(file_path))
  ```
- `docs/roadmap/phase_2/PLAN.md:60` mentions "sync first, async later" pattern
- No Celery, RQ, or task queue in dependencies

**Impact:** Large files may timeout. Phase 2 should add async processing before production scale.

---

## 3. Bioprocess Workflow Validation Checklist

Mapping of scientist workflows to roadmap coverage:

| Workflow | Phase | Implementation | Gap |
|----------|-------|----------------|-----|
| Upload CSV from bioreactor | Exists | `POST /api/upload` | None |
| View single-run time series | Exists | `/analytics?file={id}` | None |
| Compare 2-5 runs | Phase 5 | `/runs/data/bulk` | No API until Phase 5 |
| Compare 20+ runs | Phase 5 | Bulk + virtualization | Performance targets undefined |
| Align by inoculation time | Phase 1 + 5 | RunEvent + alignment anchor | Event taxonomy not enumerated |
| Align by induction time | Phase 1 + 5 | RunEvent + alignment anchor | Event taxonomy not enumerated |
| Add offline assay data | Phase 6 | Sample/assay integration | None |
| Convert units (g/L to mM) | Phase 3 | Unit conversion rules | Rules not specified |
| Review auto-created metrics | Phase 3 | Admin approval workflow | Workflow details sparse |
| Export run data for report | Phase 5 | Export endpoint | Format options undefined |
| Track data lineage | Phase 2 | MeasurementRaw → Curated | None |
| Audit who changed what | Phase 4 + 7 | AuditLog + RBAC | None |

**Validation method:** Cross-reference each workflow against phase PLANs and FEATURE_ROADMAP.md.

---

## 4. Phase Sequencing Recommendations

The unified review notes sequencing risks. These are concrete recommendations:

### 4.1 Move Basic Unit Storage to Phase 2

**Current plan:**
- Phase 2: Staged ingestion (Raw → Normalized → Curated)
- Phase 3: Unit conversion rules

**Problem:** `docs/roadmap/phase_2/PLAN.md:50` defines a "Normalize" stage, but unit conversion rules aren't available until Phase 3.

**Recommendation:** In Phase 2, store both units without conversion:
```python
class MeasurementNormalized:
    original_unit_id: UUID      # Unit from source data
    target_unit_id: UUID | None # Desired unit (NULL until Phase 3)
    value_original: float       # Value in original unit
    value_normalized: float | None  # Converted value (NULL until Phase 3)
```

This avoids rework when Phase 3 adds conversion logic.

---

### 4.2 Add Bulk Data Endpoint Earlier

**Current plan:**
- Phase 1: Single-run endpoints (`GET /runs/{run_id}/data`)
- Phase 5: Bulk endpoint (`POST /runs/data/bulk`)

**Problem:** Frontend multi-run comparison development is blocked until Phase 5.

**Evidence:** `docs/roadmap/phase_5/PLAN.md:20` introduces bulk endpoint.

**Recommendation:** Add basic bulk endpoint in Phase 1 or 2:
```
POST /data/bulk
Body: { "run_ids": [...], "metrics": [...], "max_points": 1000 }
Response: { "runs": { "<id>": { "times": [...], "values": {...} } } }
```

Alignment modes can be added in Phase 5; the basic endpoint unblocks frontend work.

---

### 4.3 Add MetricMapping Table to Phase 2

**Current plan:**
- Phase 2: Staged ingestion with replayability goal
- Phase 3: Mapping persistence per DataSource

**Problem:** `docs/roadmap/phase_2/PLAN.md:17` states mapping history is not persisted, but replayability requires knowing original resolution decisions.

**Evidence:** `backend/app/api/endpoints/upload.py:99-100` stores `resolution_status` only in metadata JSONB, not a queryable table.

**Recommendation:** Add `MetricMapping` table in Phase 2:
```sql
CREATE TABLE metric_mappings (
    id UUID PRIMARY KEY,
    data_source_id UUID REFERENCES data_sources(id),
    column_name TEXT NOT NULL,
    resolved_metric_id UUID REFERENCES measurement_types(id),
    confidence FLOAT,
    candidates JSONB,  -- All candidates considered
    resolution_method TEXT,  -- 'exact', 'fuzzy', 'auto_created', 'manual'
    created_at TIMESTAMP DEFAULT NOW()
);
```

---

## 5. Model Fields Inventory

### 5.1 Fields Already Implemented

**File:** `backend/app/models/domain.py`

| Field | Line | Added In | Purpose |
|-------|------|----------|---------|
| `MeasurementType.alternative_names` | 166 | Migration 0003 | Fuzzy matching aliases |
| `MeasurementType.molar_mass` | 167 | Migration 0003 | Concentration conversions |
| `MeasurementType.is_timeseries` | 168 | Migration 0003 | Distinguish scalar vs series |
| `MeasurementType.measurement_category` | 169 | Migration 0003 | Grouping (e.g., 'process_variable') |
| `MeasurementType.is_active` | 170 | Migration 0003 | Soft disable metrics |
| `MeasurementType.is_reviewed` | 171 | Migration 0003 | Admin approval flag |
| `MeasurementType.analysis_role` | 172 | Migration 0004 | 'biomass', 'product', 'substrate', 'peak' |
| `MetricHierarchy` (table) | 182-206 | Migration 0003 | Parent-child metric relationships |
| `RunMetric` (table) | 355-405 | Migration 0003 | Scalar run-level metrics |

### 5.2 Fields Still Missing for Phase 3

Based on `docs/FEATURE_ROADMAP.md` and `docs/roadmap/phase_3/PLAN.md`:

| Field | Purpose | Phase |
|-------|---------|-------|
| `MeasurementType.method` | Measurement method qualifier | 3 |
| `MeasurementType.basis` | Measurement basis (wet/dry) | 3 |
| `MeasurementType.wavelength` | For optical measurements | 3 |
| `MeasurementType.assay_type` | For offline assays | 3 |
| `MetricVersion` (table) | Revision history for metrics | 3 |
| `UnitConversionRule` (table) | Conversion factors and formulas | 3 |

---

## 6. FEATURE_ROADMAP.md Stale Content

The unified review notes the metrics router issue. Additional stale chunks:

| Chunk | Location | Issue | Evidence |
|-------|----------|-------|----------|
| 1.1 | lines ~850-880 | Describes adding `alternative_names`, `is_reviewed`, etc. | Already exist: `domain.py:166-171` |
| 1.2 | lines ~880-920 | Describes adding `MetricHierarchy` | Already exists: `domain.py:182` |
| 1.4 | lines ~920-932 | Says "add metrics router" | Already registered: `main.py:28` |

**Recommendation:** Audit all FEATURE_ROADMAP.md chunks against current codebase. Mark completed chunks or remove them.

---

## 7. Proposed RunEvent Taxonomy

The unified review notes the taxonomy is "referenced but not enumerated." Proposed enum:

```python
# Recommended addition to backend/app/models/domain.py

from enum import Enum

class RunEventType(str, Enum):
    """Canonical event types for run lifecycle and alignment."""

    # Lifecycle events
    run_start = "run_start"          # Run officially begins
    run_end = "run_end"              # Run officially ends

    # Biological events (alignment anchors)
    inoculation = "inoculation"      # Culture inoculated into vessel
    induction = "induction"          # Induction triggered (e.g., IPTG added)
    harvest = "harvest"              # Culture harvested

    # Feeding events
    feed_start = "feed_start"        # Fed-batch feeding begins
    feed_end = "feed_end"            # Fed-batch feeding ends

    # Phase transitions
    phase_change = "phase_change"    # Growth phase transition (lag→log→stationary)

    # Operational events
    sample = "sample"                # Sample taken for offline analysis
    alarm = "alarm"                  # System alarm triggered
    deviation = "deviation"          # Process deviation recorded

    # Annotations
    note = "note"                    # Free-form operator note
```

**Evidence for these types:**
- `docs/roadmap/phase_0/PLAN.md:76`: "run_start, inoculation, induction, feed_start, harvest"
- `docs/roadmap/phase_0/domain-contract.md:19-20`: "inoculation, induction, feed start, harvest, alarm, deviation note"
- `docs/roadmap/phase_1/PLAN.md:48`: "event_type taxonomy"

**Usage:** RunEvent table would have `event_type` column using this enum.

---

## 8. Verification Instructions for Other Agents

To validate these findings:

### 8.1 Verify Model Fields Exist
```bash
grep -n "alternative_names\|is_reviewed\|is_active\|measurement_category\|molar_mass\|is_timeseries\|analysis_role" backend/app/models/domain.py
```
Expected: Lines 166-172 should show these fields.

### 8.2 Verify Metrics Router Registered
```bash
grep -n "metrics.router" backend/app/main.py
```
Expected: Line 28 should show `app.include_router(metrics.router, ...)`.

### 8.3 Verify Direct Fetch Calls
```bash
grep -rn "await fetch(" frontend/src/features/
```
Expected: Hits in `use-bioprocess-data.ts`, `use-analysis.ts`, `file-upload.tsx`.

### 8.4 Verify Resolution Status Storage
```bash
grep -n "resolution_status" backend/app/api/endpoints/upload.py
```
Expected: Line ~100 shows it's stored in `upload_metadata`, not a separate table.

### 8.5 Verify Timestamp Deletion
```bash
sed -n '130,145p' backend/app/core/csv_processor.py
```
Expected: Lines 136-139 show `del m2['timestamp']`.

---

## Summary

| Category | Count | Key Items |
|----------|-------|-----------|
| Open questions | 4 | Run/Experiment structure, ts_utc handling, approval scope, perf targets |
| Implicit assumptions | 4 | Doc-only Phase 0, forward migrations, single-tenant, sync ingestion |
| Workflow gaps | 3 | Bulk API timing, event taxonomy, performance targets |
| Sequencing recommendations | 3 | Unit storage, bulk endpoint, MetricMapping table |
| Stale FEATURE_ROADMAP chunks | 3 | Chunks 1.1, 1.2, 1.4 |
| Proposed additions | 1 | RunEventType enum |

These findings complement `unified_review.md` and should be validated before Phase 1 implementation begins.
