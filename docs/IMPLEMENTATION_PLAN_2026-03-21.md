# FermPlot Implementation Master Plan — 2026-03-21

**Status:** Ready for Wave 0 (Foundation & Contract Locking)  
**Reviewed by:** Sappho (inline) + Codex (gpt-5.4)  
**Source docs:** issue-breakdown.md, issue-breakdown-review.md, issue-breakdown-review-followup.md, codex-implementation-analysis.md

---

## Executive Summary

The original issue breakdown identifies ~97 sub-issues across 28 parent issues. After parallel review by two models against the live repo state, **we do not recommend dispatching the original tree as-is.**

The repo is closer to "needs foundation and contract locking" than "ready for broad parallel coding." The issue breakdown correctly identifies the work items, but the live codebase has structural gaps that must be resolved first or agents will invent conflicting solutions.

**Approach:**

1. **Wave 0 — Foundation & Contract Locking:** Lock missing contracts and build missing infrastructure (5-6 agents)
2. **Waves 1-7 — Parallel Implementation:** Execute the 28 parent issues in 7 synchronized waves (25-30 agents total)

---

## Part 1: Current State (Validated Against Repo)

### What works today

- **Metrics vertical slice:** Full end-to-end live (backend API ↔ frontend client ↔ UI)
- **Upload and ingestion:** Pipeline works, but has two critical issues:
  - No way to attach data to existing runs (blocks assay uploads)
  - Source files deleted after success (breaks reprocessing and export)
- **Analysis layer:** `BioprocessCalculator` and `/api/analyze/{file_id}` exist (growth rate, yield, peaks)
- **Runs frontend:** Partially mock-based (list uses demo data, no detail page)
- **Analytics page:** Mixed mode (can load real file data, but comparison/grid shows demo JSON)

### What doesn't exist (but is required)

1. **Runs API client & detail route** — `frontend/src/features/runs/` loads mock data; no `[id]` page
2. **User identity model** — Auth is API-key only; no users, roles, permissions, or current-user endpoint
3. **Run temporal boundaries** — `Run.run_start_ts_utc` and `Run.run_end_ts_utc` never populated
4. **Multi-source uploads** — Upload always creates new Run; no attach-to-existing-run flow
5. **Durable source-file retention** — Uploaded files deleted after success
6. **Metric identity contract** — Qualifier/uniqueness/versioning rules undefined
7. **Canonical measurement R/W contract** — Quality vocab broken, read model undefined, no correction API
8. **Comparison route & URL state** — No `/analytics/compare` page or shared state handling

### Live repo conflicts that will break parallel work

- **Quality vocab:** DB constraint allows `good|suspect|bad`, pipeline writes `questionable`
- **Unit conversions:** `Unit` already has `conversion_factor` and `base_unit_id` fields; #168 proposes a second system
- **Metric versioning:** #166 and #188 both propose competing history mechanisms
- **Audit APIs:** #139 and #174 both define `GET /api/audit-logs` with different filter surfaces
- **Measurement read model:** APIs read curated `Measurement`; quality work targets `MeasurementNormalized`
- **Migration namespace:** Hardcoded revision filenames in docs will collide with parallel agents

---

## Part 2: What Must Be Done First (Wave 0)

These are **foundation issues** that don't exist yet and must be locked before broad parallel dispatch.

### Wave 0 Work Items (5-6 agents)

| Item | Scope | Deliverable | Unblocks |
|------|-------|-------------|----------|
| **#0.1: Runs frontend foundation** | Wire backend runs API, create live runs list client, create `/runs/[id]` detail page shell with shared data panel | Real runs API client + detail route + DTO adapter | #180, #181, #182, #183, #184, #185 |
| **#0.2: User identity foundation** | Design and build User/Role/Permission models, current-user endpoint, frontend current-user context, migrate API-key actor strings to user principals | User model + RBAC table schema + auth layer refactor + frontend state | #186, #187, #188 |
| **#0.3: Upload to existing run + source-file retention** | Allow uploads to attach to existing runs, persist source files durably with provenance rules, define reprocess semantics | Upload API contract + source storage decision + IngestionPipeline.reprocess() fix | #162, #181, #184 |
| **#0.4: Run temporal boundaries** | Populate `run_start_ts_utc` and `run_end_ts_utc` during ingestion, backfill existing runs from measurement timestamps | Migration + ingestion hook + backfill script | #176, #182, #185 |
| **#0.5: Metric identity & versioning contract** | Lock uniqueness rules (code/qualifier/family), auto-creation behavior, versioning strategy, unit normalization extension vs replacement | Design doc + schema sketch + CSV processor spec | #165, #166, #168 |
| **#0.6: Canonical measurement R/W contract** | Fix quality vocabulary, define canonical read surfaces per use case, define one correction execution path, standardize flag schema | Design doc + migration for vocab fix + measurement correction API skeleton | #171, #172, #173, #174, #175, #188 |

**Wave 0 Exit Criteria:**
- All 6 foundations are specced and linked into the open issues
- Foundation code (identity, runs API, upload refactor) is merged
- All 28 parent issues have been revised with updated sub-issue specs
- No agent task requires invention of new contracts

---

## Part 3: Dispatch Plan (Waves 1-7)

Once Wave 0 is done, execute these 7 waves in sequence. Issues **within** a wave are parallelizable.

### Wave 1: Backend Hardening (4 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#152** Rate limiting | READY | 2 | Apply decorators to all read endpoints; env config already exists |
| **#156** TLS/HTTPS | NEEDS_REVISION | 2 | Fix compose paths; clarify cert injection model |
| **#162** Idempotent reprocessing | NEEDS_REVISION | 2 | Use `DataSource.checksum`; remove upload dedup sub-issue; add reprocess retry logic |
| **#164** RunMetric FK fix | READY | 2 | Straightforward schema migration + code update; low risk |
| **#170** Fix metrics update endpoint | READY | 1 | Add missing field propagation; localized bug fix |

**Parallelizable:** All 5 issues can run simultaneously.

### Wave 2: Metric Model Stack (3 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#165** Metric qualifiers | NEEDS_REVISION | 2 | Update to include CSV auto-creation qualifier handling |
| **#166** Metric versioning | NEEDS_REVISION | 3 | Rewrite to use MetricRevision table; resolve #170 first |
| **#168** Unit normalization | NEEDS_REVISION | 4 | Clarify: extend Unit or replace conversion system; fix inverse conversion math |

**Parallelizable:** All 3 issues can run simultaneously after #170 merges and metric contract is locked.

### Wave 3: Quality & Curation Backend (4-5 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#172** Quality storage (revised) | NEEDS_REVISION | 3 | Use existing `quality`/`validation_flags`; extend, don't duplicate |
| **#171** Quality rules engine | NEEDS_REVISION | 6 | Rewrite rules to output standardized `QualityFlag` shape; add base class + 5 rule impls |
| **#173** CurationAction model | NEEDS_REVISION | 3 | Add correction execution surface dependency |
| **#174** Curation APIs (revised) | NEEDS_REVISION | 3 | Remove duplicate audit API; keep curation endpoints; depend on #173 |
| **#139** Audit log enforcement (revised) | NEEDS_REVISION | 5 | Clarify trigger vs defense-in-depth; consolidate audit query API; define hash-chain concurrency |

**Parallelizable:** #172 + #171 + #173 can run together; #174 depends on #173; #139 can run in parallel but affects #174's audit API.

### Wave 4: Comparison Backend (3-4 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#175** Bulk data endpoint (revised) | NEEDS_REVISION | 3 | Clarify read model (curated vs normalized); fix run_id FK assumption |
| **#176** Time alignment | NEEDS_REVISION | 4 | Depends on #175 + temporal-boundary foundation |
| **#180** Comparison routing & state | NEEDS_REVISION | 4 | Create `/analytics/compare` route; move URL state ownership here |

**Parallelizable:** #175 + #180 can run together; #176 depends on #175.

### Wave 5: Comparison UI (2-3 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#178** Small multiples grid | READY (after Wave 4) | 5 | Depends on real #175 API + #180 URL state |
| **#179** Overlay chart | READY (after Wave 4) | 4 | Depends on real #175 API + #180 URL state |

**Parallelizable:** Both can run simultaneously.

### Wave 6: Run-Detail Domain Expansion (4-5 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#183** Equipment linkage | NEEDS_REVISION | 4 | Start first; add run-detail equipment panel |
| **#182** Calibration tracking (revised) | NEEDS_REVISION | 4 | Hard dependency on #183; align API naming |
| **#181** Offline assay data | NEEDS_REVISION | 5 | Depends on Wave 0 upload-to-existing-run foundation |
| **#184** Run export bundle (revised) | NEEDS_REVISION | 5 | Depends on Wave 0 source-file retention; add CSV injection mitigation |
| **#185** Experiment grouping (revised) | NEEDS_REVISION | 5 | Lock experiments vs projects naming; populate run DTO with experiment metadata |

**Parallelizable:** Start with #183, then #182; #181/#184/#185 can run in parallel.

### Wave 7: Governance & Compliance (4-5 agents)

| Issue | Status | Sub-count | Notes |
|-------|--------|-----------|-------|
| **#186** RBAC (revised) | NEEDS_REVISION | 6 | Depends on Wave 0 identity foundation; permission matrix explicit |
| **#187** Approval workflows (revised) | NEEDS_REVISION | 5 | Depends on #186 + Wave 0 identity |
| **#188** Change control (revised) | NEEDS_REVISION | 5 | Depends on #186 + #166 (metric versioning) + #173/#174 (correction) |
| **#177** Derived metrics (revised) | NEEDS_REVISION | 4 | Reuse `BioprocessCalculator`; define invalidation triggers |

**Parallelizable:** #186 → #187; #188 requires both #186 and metric/curation work from prior waves; #177 can run in parallel.

---

## Part 4: Scope Conflict Resolutions

Both models independently identified the same 4 overlaps. These are the agreed resolutions:

### 1. Audit log query APIs (#139 vs #174)
**Resolution:** Keep one authoritative `GET /api/audit-logs` under #139; remove the duplicate from #174. Use one filter surface: `actor`, `action`, `target_type`, `target_id`, `date_from`, `date_to`, pagination, optional CSV export.

### 2. Metric versioning (#166 vs #188)
**Resolution:** Make #166 the only metric history mechanism. Keep mutable `MeasurementType` rows + `MetricRevision` history table. Rewrite #188 so change control wraps metric edits in `ChangeRequest` and approval flows, then calls the #166 revision writer on apply.

### 3. Quality storage (#171 / #172)
**Resolution:** Do not introduce `quality_status`/`quality_reasons` as a second storage scheme. Extend and standardize the existing `measurements_normalized.quality` and `validation_flags` model. Define how that state is exposed through curated reads.

### 4. Curation vs correction (#173 / #174 / #188)
**Resolution:** Separate "ledger" from "execution." Use a single correction execution surface for actual data mutation. `CurationAction` is the intent/history/audit envelope referencing the executed correction or remap operation.

Specifics:
- `mark_invalid` → mutates the canonical correction surface + records `CurationAction`
- `remap_metric` → mutates `MetricMapping` + optionally reprocesses affected curated rows
- `add_deviation_note` → ledger-only, no data mutation
- Every executable correction produces one audit entry and one lineage record
- Reversal semantics operate on the correction service, not just on the curation record row

---

## Part 5: Risk Assessment

### Highest-Risk Items

| Risk | Severity | Mitigation |
|------|----------|------------|
| **Metric identity** — Qualifiers, uniqueness, versioning, and unit normalization are tightly coupled. Agent code for #165/#166/#168 will conflict if implemented independently. | HIGH | Wave 0 locks uniqueness rules, auto-creation behavior, versioning strategy, unit system choice |
| **Measurement R/W model** — The repo has raw → normalized → curated. Quality work targets normalized, read APIs use curated. Three agents implementing corrections, quality flags, and bulk data independently will fork the data lineage. | HIGH | Wave 0 locks canonical read/write surfaces, flag propagation rules, shared QualityFlag shape |
| **Source-file retention** — Current uploads delete files after success. #162 (reprocessing), #181 (assay uploads), and #184 (export) all assume files are durable. | HIGH | Wave 0 fixes storage, provenance, and reprocess contract |
| **Identity transition** — Auth returns API-key actor strings. RBAC, approvals, and audit all need real users. | HIGH | Wave 0 merges identity foundation before any governance work |
| **Alembic migration collisions** — Hardcoded future revision filenames in docs will collide with parallel agents. | MEDIUM | Agents use Alembic auto-naming; orchestrator handles revision sequencing |
| **Quality vocabulary mismatch** — DB allows `good\|suspect\|bad`, pipeline writes `questionable`, #171/#172 proposes yet another vocabulary. | MEDIUM | Wave 0 locks vocabulary, fixes DB constraint, updates pipeline |
| **Comparison read model** — #175/#176/#178/#179 assume direct `run_id` on normalized rows, but that FK is implicit through DataSource. | MEDIUM | Wave 0 clarifies join strategy and response DTO |
| **Audit hash-chain concurrency** — Naive app-side "use previous row hash" is not safe for concurrent inserts. | MEDIUM | #139 spec must define concurrency-safe insertion model |

### Areas where agent-generated code is most likely to conflict

- `backend/app/models/domain.py`
- `backend/app/api/endpoints/metrics.py`
- `backend/app/services/ingestion_pipeline.py`
- `frontend/src/features/runs/`
- `frontend/src/lib/api/index.ts` and endpoint modules
- New Alembic revisions branching from `0010`

---

## Part 6: Agent Readiness Assessment

| Issue | Rating | Why |
|-------|--------|-----|
| **#139** Audit log enforcement | NEEDS_REVISION | Repo already has DB-role append-only protection in `0006_security_baseline.py`; query API overlaps #174; hash-chain concurrency unspecified |
| **#142** API inventory | NEEDS_REVISION | Should target existing `docs/roadmap/phase_0/api-inventory.md` or supersede it; TS placeholder guidance should use `Error` not `NotImplementedError` |
| **#152** Rate limiting | READY | `rate_limit.py` already has env-driven limits; remaining work is endpoint audit + decorator application |
| **#156** TLS/HTTPS | NEEDS_REVISION | References wrong compose path (`docker/docker-compose.yml` doesn't exist) |
| **#162** Idempotent reprocessing | NEEDS_REVISION | Checksum already exists on `DataSource.checksum`; misses source-file retention problem |
| **#164** RunMetric FK fix | READY | Schema cleanup; RunMetric not on any live endpoint's hot path |
| **#165** Metric qualifiers | BLOCKED | Qualifiers affect identity, uniqueness, CSV auto-creation, resolver semantics — contracts undefined |
| **#166** Metric versioning | BLOCKED | Conflicts with #188; no agreed answer for historical measurement references |
| **#168** Unit normalization | BLOCKED | Unit already has conversion fields; issue doesn't decide extend vs replace |
| **#170** Fix metrics update | READY | Localized bug fix in live vertical slice |
| **#171** Quality rules engine | BLOCKED | Flag schema, canonical read surface, quality vocabulary unsettled |
| **#172** Quality flags | BLOCKED | Live schema already has `quality`/`validation_flags`; proposed storage model must be rewritten |
| **#173** CurationAction model | BLOCKED | No underlying correction execution surface or canonical mutation rules |
| **#174** Curation APIs | BLOCKED | Depends on #173; overlaps #139 on audit APIs; curation semantics unresolved |
| **#175** Bulk data endpoint | NEEDS_REVISION | Assumes normalized rows keyed by `run_id`; doesn't choose canonical comparison read model |
| **#176** Time alignment | BLOCKED | Depends on revised #175 + temporal-boundary foundation (run_start_ts_utc unpopulated) |
| **#177** Derived metrics | NEEDS_REVISION | Should reuse `BioprocessCalculator`; needs invalidation/freshness trigger definition |
| **#178** Comparison: small multiples | BLOCKED | Depends on #175, #180, runs frontend foundation |
| **#179** Comparison: overlay chart | BLOCKED | Same as #178 + needs shared URL/view state |
| **#180** Comparison routing | BLOCKED | Assumes live runs list and detail entry points that don't exist |
| **#181** Offline assay data | BLOCKED | Requires attach-to-existing-run + assay time semantics against run boundaries |
| **#182** Calibration tracking | BLOCKED | Run-context calibration depends on equipment linkage + run detail surface |
| **#183** Equipment linkage | BLOCKED | Run-detail equipment panel needs run detail route; equipment area is placeholder |
| **#184** Run export bundle | BLOCKED | Source files not durable; assumes run detail entry point for UI |
| **#185** Experiment grouping | BLOCKED | `Experiment` (backend) vs `/projects` (frontend) naming mismatch; assumes live run surfaces |
| **#186** RBAC | BLOCKED | No user identity layer; only API-key actors |
| **#187** Approval workflows | BLOCKED | Requires identity foundation + permission model |
| **#188** Change control | BLOCKED | Overlaps metric versioning with #166; no measurement update path; needs identity + correction foundations |

**Summary:** 3 READY, 8 NEEDS_REVISION, 17 BLOCKED

---

## Part 7: Open Questions for Wave 0

These should be resolved during foundation work:

1. **Metric code generation:** Can two metrics with the same display_name and different qualifiers coexist? If yes, how does the code generator handle it?
2. **Run-start fallback:** When `run_start_ts_utc` is null, what is the alignment anchor for comparisons?
3. **Multi-source joins:** For multi-source runs, should normalized data be denormalized with a `run_id` column or queried through DataSource?
4. **Correction lineage:** When a measurement is corrected, do we update the curated `Measurement` row or create a new row with lineage metadata?
5. **Assay timestamps:** When assay data is ingested with only sample_time (not absolute timestamp), how is it mapped to run time?
6. **Export scope:** Should exported runs include source files from all data sources, or only the primary?
7. **Approval required-action matrix:** Which writes require approval immediately vs. which are soft-gated?
8. **Identity migration:** Do existing API keys continue to work after the identity foundation lands, or is there a cutover?

---

## Next Step

Create 6 new Wave 0 foundation issues in GitHub, dispatch agents, merge foundations, revise all 28 parent issues with updated specs, then begin Wave 1.

---

**Document prepared by:** Sappho (inline) + Codex (gpt-5.4) parallel review  
**Date:** 2026-03-21
