# FermPlot Implementation Master Plan — 2026-03-21

**Status:** Refreshed against the live GitHub backlog on 2026-03-22  
**Reviewed by:** Sappho (inline) + Codex (gpt-5.4)  
**Role of this document:** Planning summary and decision record. The live GitHub issue queue is the authoritative execution source.

---

## Executive Summary

The planning docs in `docs/` remain useful context, but they are no longer the dispatch source for implementation work. Since the original review, the missing Wave 0 foundations have already been created in GitHub as `#192` through `#197`, and Wave 1 already has executable child issues open as `#198` through `#202`.

From this point forward:

1. **GitHub issues and wave labels drive execution order**
2. **Parent issues are umbrellas or checklists, not concurrent coding tickets**
3. **Only executable leaf issues should be dispatched**
4. **Contract decisions live in `docs/contracts/` and must be referenced by dependent issues**

---

## Current Execution Source

### Authoritative backlog

- **Wave 0:** `#142`, `#192`, `#193`, `#194`, `#195`, `#196`, `#197`
- **Wave 1 leaf issues already created:** `#198`, `#199`, `#200`, `#201`, `#202`
- **Parent issues still needing revision before dispatch:** `#139`, `#162`, `#165`, `#166`, `#168`, `#171`, `#172`, `#173`, `#174`, `#175`, `#177`, `#182`, `#186`, `#188`

### Repo facts that still matter

- The metrics stack is the only real end-to-end vertical slice today.
- The runs frontend is still mock-based and lacks a detail route.
- Uploads still create a new run per file and clean up source files after success.
- `Run.run_start_ts_utc` and `Run.run_end_ts_utc` exist but are not populated by ingestion.
- Quality state is split across a broken vocabulary: the database allows `good|suspect|bad`, while the ingestion pipeline writes `questionable`.
- `Unit` already has `conversion_factor` and `base_unit_id`, so unit normalization must extend the existing model rather than fork it.
- API-key auth still returns actor strings, so identity and RBAC work must preserve backward compatibility during the transition.

---

## Wave 0 Sequencing

Wave 0 is no longer “create the foundations.” It is “finish the foundations already in the backlog, then unlock later waves.”

### Required order

1. **`#142` first**
   - Remove or clearly mark placeholder frontend API clients and re-exports.
   - Prevent later frontend issues from extending the wrong API surfaces.

2. **`#192`, `#194`, and `#195` in parallel**
   - Runs frontend foundation
   - Upload-to-existing-run plus durable source-file retention
   - Run temporal boundary population and backfill

3. **`#193` in parallel with the API-key compatibility assumption locked**
   - Keep API keys working by mapping them to non-human service principals
   - Defer JWT expansion to later auth work

4. **`#196` and `#197` as hard design gates**
   - `#196` must be closed before dispatching `#165`, `#166`, or `#168`
   - `#197` must be closed before dispatching `#171`, `#172`, `#173`, `#174`, `#175`, or `#188`

### Wave 0 exit criteria

- `#142` is merged and placeholder frontend clients or re-exports are removed or explicitly marked non-production.
- `#192`, `#194`, and `#195` are merged or decomposed into agent-ready leaf issues with no unresolved contracts.
- `#193` defines a principal model, ships `GET /api/auth/me`, and keeps API-key auth working.
- `#196` and `#197` are backed by committed contract docs in [`docs/contracts/metric-identity.md`](~/Documents/GitHub/fermplot-redesign/docs/contracts/metric-identity.md) and [`docs/contracts/measurement-rw.md`](~/Documents/GitHub/fermplot-redesign/docs/contracts/measurement-rw.md).
- No Wave 2, 3, or 4 issue is still ambiguous about identity, metric versioning, quality storage, canonical read model, or correction semantics.

---

## Dispatch Rules

### Issue hygiene

- Every backend issue must name its canonical source tables or API surfaces.
- Every frontend issue must say whether it uses mock data, an existing API, or a new API.
- Every migration issue must create the next Alembic revision at implementation time instead of using a hardcoded future filename.
- Parent issues should summarize scope and dependencies; child issues should carry the executable implementation steps.
- Child issue naming should follow the `#parent-subissue` pattern consistently.

### Do not dispatch both parent and child issues

- Do not dispatch both `#152` and `#198/#199`
- Do not dispatch both `#164` and `#200/#201`
- Do not dispatch both `#170` and `#202`

### Cluster rewrites required before dispatch

- `#139/#174`: one audit-log query API only, owned by `#139`
- `#165/#166/#168`: rewrite against the metric identity contract in `#196`
- `#171/#172/#173/#174/#175/#188`: rewrite against the measurement read/write contract in `#197`
- `#162`: rewrite around durable files, `DataSource.checksum`, and explicit dedup behavior
- `#182`: mark as hard-blocked on `#183`
- `#177`: keep late in the plan and remove any v1 requirement that comparison endpoints consume cached derived metrics

---

## Locked Decisions

These decisions are no longer open questions. Later issues should reference them directly.

### Metric identity and versioning

- Use mutable `MeasurementType` rows plus a `MetricRevision` history table.
- Do not build a second metric-history system under `#188`.
- Metric identity is based on a stable code plus qualifier fields, not display name alone.
- Auto-created metrics remain allowed, but unresolved qualifier details must be marked as reviewable metadata instead of inventing a second metric family system.

### Unit normalization

- Extend the existing `Unit` model for v1 instead of adding a parallel conversion system.
- Preserve original value and original unit alongside normalized values where normalization occurs.
- Do not seed a generic `mmHg ↔ %DO` conversion.
- Inverse conversion logic must handle offsets correctly.

### Canonical measurement surfaces

- Use curated `Measurement` for run detail, comparison, and export.
- Use `MeasurementNormalized` for quality review and rules/debugging views.
- Comparison and export should not read normalized rows directly as their public source of truth.

### Canonical mutation surface

- Build one correction service for actual curated-data mutation.
- `CurationAction` is the ledger and audit wrapper around that service, not a second mutation path.
- `mark_invalid` mutates the canonical correction surface and records lineage.
- `remap_metric` updates `MetricMapping` and reprocesses affected curated rows through one service path.
- `add_deviation_note` is ledger-only.

### Quality vocabulary and flags

- Standardize on `good | suspect | bad`.
- Treat interpolation as a flag, not a quality enum value.
- Persist rule output in `validation_flags` using one shared structure:
  - `{rule, severity, message, params}`

### Identity and RBAC

- Keep API keys working in Wave 0 by mapping them to non-human service principals.
- Use the role vocabulary `admin`, `scientist`, `technician`, `viewer`.
- Do not introduce `operator` as a parallel role name.

### Upload deduplication and temporal fallback

- Same checksum within the same run reuses the existing data source unless `force_reprocess` is requested.
- The same checksum across different runs is allowed and tracked as separate provenance.
- Populate `run_start_ts_utc` and `run_end_ts_utc` during ingestion.
- If absolute timestamps are missing, derive temporal boundaries from upload time plus relative offsets.
- Only warn or skip alignment when a run still cannot be resolved after backfill.

---

## Updated Wave Summary

### Wave 1: Backend hardening

- Prefer dispatching the leaf issues already created for `#152`, `#164`, and `#170`
- Keep `#156` and `#162` in revision until their bodies match the current repo and Wave 0 assumptions

### Wave 2: Metric model stack

- Blocked on `#196`
- Includes `#165`, `#166`, `#168`

### Wave 3: Quality and curation backend

- Blocked on `#197`
- Includes `#139`, `#171`, `#172`, `#173`, `#174`

### Wave 4: Comparison backend

- Blocked on `#197` and `#195`
- Includes `#175`, `#176`, `#180`

### Wave 5: Comparison UI

- Depends on a real comparison backend and the runs frontend foundation
- Includes `#178`, `#179`

### Wave 6: Run-detail domain expansion

- `#183` must land before `#182`
- `#181`, `#184`, and `#185` all depend on the Wave 0 runs and upload foundations

### Wave 7: Governance and compliance

- `#177` remains late and should reuse existing analytics logic
- `#186`, `#187`, and `#188` depend on the Wave 0 identity foundation

---

## Next Step

Use the GitHub backlog as the live implementation queue:

1. Execute `#142`
2. Implement `#192`, `#193`, `#194`, and `#195`
3. Close the design work in `#196` and `#197` using the contract docs in `docs/contracts/`
4. Revise blocked parent issues to reference the locked contracts
5. Dispatch only leaf issues after those revisions are complete

---

**Note:** `#126` remains outside this feature-delivery execution plan. It is a separate security and open-source hygiene task.
