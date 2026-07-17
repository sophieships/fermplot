# Workspace-Scoped Demo Data Implementation Plan

Last reviewed: 2026-07-16.

## Outcome

FermPlot will provide two realistic local-development personas without mixing demo data,
quality fixtures, or integration-test records:

- **Developer** can access a Development Sandbox containing the intended legacy synthetic
  data and explicitly selected QA fixtures.
- **Company Scientist** can access a Fictional Company History workspace containing the
  generated company-scale corpus.
- A test-only **Workspace Administrator** can access both workspaces so authorization and
  switching can be verified.

Workspaces, rather than profiles, own data. Profiles receive workspace access through
memberships. This keeps authorization independent from the eventual production login provider
and lets one real user belong to more than one workspace.

Organization-level ownership is deferred. It would add migration and policy surface without
serving the two-workspace use case yet. A future organization can own multiple workspaces when
billing, domain management, or organization-wide policy becomes real product scope.

This series does not add nightly jobs, scheduled jobs, expanded CI matrices, or new required
checks. Small security and migration tests remain part of the existing suites. The heavier
cross-feature and full-corpus acceptance workflow is exposed as a local command and manual
runbook.

## Current-State Baseline

The following database counts were observed on one development machine on 2026-07-15; they are not
reproducible from the repository alone:

- 114 runs: one intended `synthetic_data_01` run and 113 repeated integration artifacts;
- no run-to-experiment assignments or workspace ownership;
- a static sidebar identity even though the frontend fetches `/api/auth/me`;
- run and comparison views that omit `limit`, thereby receiving the backend's default first 50 rows.

The repository itself contains six legacy v1 CSVs, seven v2 QA fixtures, twenty-five v2 comparison
fixtures, a committed twelve-run v3 company-history preview, a deterministic 1,000-run campaign,
and a corpus loader that calls the production ingestion pipeline.

## Locked Scope Contracts

These contracts are implemented and tested before workspace enforcement or frontend switching is
enabled. PR 2 initially adds nullable ownership columns so every intermediate PR remains writable.
PR 6 enforces the final non-null constraints only after every HTTP and non-HTTP writer is migrated.

### Direct workspace ownership

| Record | Final ownership decision | Reason |
| --- | --- | --- |
| `Workspace` | Root record | Access, status, and stable slug |
| `Experiment` | Direct non-null `workspace_id` | Top-level list and run grouping |
| `Run` | Direct non-null `workspace_id` | Primary authorization and query boundary |
| `UploadedFile` | Direct non-null `workspace_id` | Failed/unattached uploads still need ownership |
| `DataSource` | Direct non-null `workspace_id` | Enforces run/file consistency and fast source lookup |
| `Measurement` | Direct non-null `workspace_id` | Preserves supported manual rows with nullable run/file links |
| `AnalysisRun` | Direct non-null `workspace_id` | May retain nullable run/file links and JSON inputs |
| `CurationAction` | Direct non-null `workspace_id` | Affected IDs are JSON and cannot safely imply scope |
| `AuditLog` | Nullable `workspace_id` added in PR 6 | Workspace actions are scoped; platform actions remain global |
| `CorpusLoad` / `CorpusLoadItem` | Non-null `workspace_id` added in PR 9 | Resumable corpus and per-entry ledger |

`Measurement.run_id` changes from `ON DELETE SET NULL` to `RESTRICT`. Manual measurements remain
supported through direct workspace ownership, while reset code must delete dependent measurement
and curation rows explicitly rather than manufacture detached history.

### Inherited workspace ownership and database invariants

Run metrics, analysis results, derived metrics, events, phases, ingestion jobs, metric mappings,
raw/normalized measurements, samples, and assay results inherit through a direct owner. They do
not receive a workspace column unless the mechanism table below explicitly calls for one.

Every direct-owner parent used by a composite FK receives a unique `(id, workspace_id)` target.
Application checks are defense in depth, not the only enforcement:

| Relationship | Database mechanism |
| --- | --- |
| `Run.experiment_id` | Composite FK to `Experiment(id, workspace_id)` |
| `DataSource.run_id` / `uploaded_file_id` | Composite FKs to the matching workspace owners |
| `Measurement.run_id` / `file_id` | Composite FKs from its direct `workspace_id`; both remain optional |
| `AnalysisRun.run_id` / `uploaded_file_id` | Composite FKs from its direct `workspace_id` |
| `RunMetric.run_id` | Existing FK plus immutable ownership-defining run key |
| `DerivedMetric.run_id` / analysis lineage | Constraint trigger verifies the analysis run/result resolves to the same run/workspace |
| `ProcessPhase` start/end events | Constraint trigger verifies both events belong to `ProcessPhase.run_id` |
| `MeasurementRaw.job_id` / `data_source_id` | Composite FK or constraint trigger verifies the job's immutable source |
| `MeasurementNormalized.raw_measurement_id` / job / source / mapping | Constraint trigger verifies one source/run lineage |
| `Measurement.normalized_measurement_id` | Constraint trigger verifies the normalized source resolves to the curated row's run/workspace |
| `Sample.run_id` / source / event | Constraint trigger verifies one run |
| `AssayResult.run_id` / sample / source / materialized measurement | Constraint trigger verifies one run/workspace |
| `CurationAction.reverses_action_id` | Composite self-FK using `(id, workspace_id)` |

The existing ingestion claim/retry class is currently invoked synchronously or directly in tests;
there is no production worker daemon or analysis-job model. The workspace snapshot is still
immutable on `IngestionJob`, and claim/retry behavior receives direct coverage.

### Workspace lifecycle, reset, and downgrade

- `active` workspaces are available through the API; `archived` workspaces are excluded and reject
  all workspace routes.
- `Legacy Quarantine` has status `quarantined`, no memberships, and is intentionally reachable only
  through documented direct database/operator inspection—even by the test platform admin.
- Ordinary APIs do not delete workspaces.
- The confirmed demo reset preserves stable workspaces, personas, memberships, role rows, and audit
  rows; it deletes corpus-ledger items, workspace demo content, and durable source files in a
  documented order, with dry-run inventory and orphan reconciliation.
- Downgrade is refused once non-quarantine workspace data exists. An explicitly destructive
  operator downgrade must declare ownership loss and pass a typed confirmation.

### Global reference records and metric identity

Metric definitions/revisions, units/conversions, the role vocabulary, and explicitly global system
settings remain global. Only a platform admin can mutate them.

Metric `code` remains globally unique. The workspace series explicitly amends the locked
`docs/contracts/metric-identity.md` behavior: ordinary ingestion must not auto-create global
`MeasurementType` rows from private CSV headers. Unknown columns remain unresolved in
workspace-owned `MetricMapping`/ingestion metadata until a platform admin promotes them. No
unreviewed ingest may inherit another workspace's validation ranges, quality rules, or unit merely
because its slug collides.

Issue #186 is reduced to role-assignment APIs, custom permissions, and administration UI. This
series owns the minimum enforcement helpers and role matrix.

### Membership and role model

- `UserRole` and `ServicePrincipalRole` are the designated platform-role mechanism; current role
  assignments and role rows are not populated.
- PR 2 inserts deterministic rows for `admin`, `scientist`, `technician`, and `viewer`. It does not
  add a CHECK that would prevent future custom roles.
- `WorkspaceMembership` contains `workspace_id`, `role_id`, `is_active`, and exactly one of
  `user_id` or `service_principal_id`.
- A database `CHECK` enforces exactly one principal FK, and unique constraints prevent duplicate
  memberships.
- `/api/auth/me` distinguishes `platform_roles` from per-workspace membership roles.

| Role | Minimum permission in this series |
| --- | --- |
| Workspace viewer | Ordinary workspace reads |
| Workspace technician | Viewer access plus uploads, reprocessing, mappings, events/phases, and sample/assay writes |
| Workspace scientist | Technician access plus analyses, materialization, curation, and reversals |
| Workspace admin | All workspace operations plus workspace audit lists/exports |
| Platform admin | Global catalog/settings/schema mutation and global audit-chain verification |

A checked-in per-route/method matrix is generated from or checked against OpenAPI and assigns every
endpoint one of those permissions. No route is allowed to remain unclassified.

### Request and authorization behavior

- `X-Workspace-ID` is the sole request workspace-context header.
- `/api/auth/me` always returns `200` without the header. It returns active memberships,
  `active_workspace`, `context_required`, platform roles, and nullable `email`.
- One active membership becomes the default. Multiple active memberships without a revalidated
  remembered/header selection return `active_workspace: null` and `context_required: true`.
- A workspace route for that ambiguous principal returns `409` with
  `{"code": "workspace_context_required"}`.
- A malformed workspace UUID returns `422`. An unknown, inactive, archived, quarantined, or
  non-member workspace returns a generic `404`. A visible object with insufficient permission
  returns `403`.
- Hidden or mixed-workspace object IDs return a generic `404` with no partial results or counts.
- New objects receive scope only from server-resolved context; request-body workspace IDs are
  rejected or ignored according to the endpoint schema.
- CORS/proxy configuration explicitly allows `X-Workspace-ID`.

Legacy API-key fallback principals cannot access workspace routes. The current single configured
API key may be registered idempotently to one `ServicePrincipal` by hash; this series does not
introduce a multi-key credential system.

### Development persona rollout

Both `require_auth` and `get_current_actor` currently return the same unpersisted development
principal when auth is disabled. Replace both paths with a seeded DB-backed user selected by a
development-only cookie/header. Selection requires all three conditions:

- `ENV=development`;
- `AUTH_MODE=disabled`;
- `WORKSPACE_ENFORCEMENT_ENABLED=true`.

The flag remains false through PR 5. PR 6 enforces final ownership constraints, enables it in the
development configuration, and proves every writer/read path is ready. Anonymous behavior remains
unchanged; the selector is not production login.

### Audit behavior

PR 4 keeps audit list/export and verification global and platform-admin-only because historical v1
rows cannot be reliably assigned to workspaces. PR 6 adds:

- nullable `workspace_id`;
- `hash_version SMALLINT NOT NULL DEFAULT 1`;
- the existing `audit_log_compute_hash` function retained byte-for-byte as v1;
- a new `audit_log_compute_hash_v2` including workspace identity;
- a trigger that writes version 2 for all new workspace and global rows;
- verifier/export/schema/partition-model support without rewriting historical hashes.

Workspace admins may then list/export v2 rows for their workspace. Global chain verification stays
platform-admin-only; v2 global rows retain null workspace and are distinguished by `hash_version`.

### Persona and data matrix

| Persona | Access and roles | Exact seeded data |
| --- | --- | --- |
| Developer | Development Sandbox `scientist` | Eight runs listed below |
| Company Scientist | Fictional Company History `scientist` | 12-run preview adopted into the optional 1,000-run corpus |
| Workspace Administrator | Both active workspaces `admin`; test-only platform admin | No additional data |

Development Sandbox contains exactly:

1. `backend/sample-data/synthetic_data_01.csv`;
2. `run_1001_clean`;
3. `run_1002_do_probe_spike`;
4. `run_1003_ph_probe_flatline`;
5. `run_1004_temp_warmup`;
6. `run_1005_negative_glucose`;
7. `run_1006_range_excursion`;
8. `run_1007_dropout`.

The seven QA runs use the matching CSV and `.truth.json` pairs under
`backend/sample-data/v2/qa/`. A checked-in heterogeneous demo manifest locks source paths, stable
run names, tags, order, expected count, and checksums. Repeated integration artifacts and the other
five legacy v1 CSVs remain outside user-facing workspaces.

### Run discovery contract

Discovery dimensions remain in `Run.run_metadata` JSONB for this series; they are synthetic/import
metadata rather than permanent relational domain columns. `RunSummary` exposes typed nullable
fields extracted in the list query—never by per-row detail requests—for:

`program`, `site`, `scale_l`, `organism`, `product`, `model_key`, `operation_mode`,
`anomaly_profile`, `campaign`, `seed`, and `tags`.

The run-list API contract is:

- `offset=0`, `limit=50`, maximum `limit=200`;
- fixed sort `created_at DESC, id DESC`;
- optional case-insensitive `search` over name and description;
- exact scalar filters matching the field names above except `scale_l`;
- `scale_l_min` and `scale_l_max` numeric filters;
- repeated `tag` parameters require every requested tag;
- filters combine with AND; null values do not match an explicit scalar filter;
- `/api/runs/facets` accepts the same filters, returns at most 50 buckets per field ordered by
  count descending then value ascending, and reports `missing_count` separately;
- totals and facets are always workspace-local and never include hidden/quarantined rows.

Expression/GIN indexes are added only when representative `EXPLAIN` output justifies them. The
typed fields are an API schema guarantee, not a decision to add synthetic-only relational columns.
Offset pagination is acceptable for the static 1,000-run target; concurrent-write drift is
documented.

### Corpus identity and load contract

- PR 8 adds `manifest_schema_version`, `campaign`, and `generator_revision` to generated entries
  and persists all discovery fields through the current loader into `run_metadata`.
- PR 9 adds a canonical corpus fingerprint, expected count, artifact checksums, load ledger, and
  durability/resume behavior.
- Every generated entry has a stable `corpus_run_key` independent of display name.
- `CorpusLoad` is unique by workspace plus canonical corpus identity/fingerprint.
- `CorpusLoadItem` records every entry and state; `Run` is unique by
  `(workspace_id, corpus_run_key)` when that key is present.
- Preview keys equal the first twelve full-corpus keys. Preview→full adopts/skips those rows and
  ends with exactly 1,000 company runs; full→preview is an idempotent no-op.
- A changed checksum under an existing key is a hard conflict. Concurrent loaders use database
  uniqueness plus row/advisory locking rather than check-before-insert.
- Crash before commit, crash after data commit but before reporting, sparse failures, and completed
  reruns all resume without duplicates.
- The loader is a privileged local operator command, not an application user or service principal.
  It requires an explicit workspace slug and actor label, never impersonates a persona, and does
  not seed global metrics. Metric seeding/promotion is a separate platform-admin prerequisite.
- The documented output root is `backend/generated-data/company_history_1k/`. Bootstrap refuses an
  output path that `git check-ignore` does not confirm is ignored.

## Pull Request Series

The GitHub series tracker is [#424](https://github.com/sophieships/fermplot-redesign/issues/424).
The implementation issue map is intentionally grouped by the PR that should close each issue:

| PR | GitHub issues |
| --- | --- |
| 1 | [#407](https://github.com/sophieships/fermplot-redesign/issues/407), [#408](https://github.com/sophieships/fermplot-redesign/issues/408) |
| 2 | [#409](https://github.com/sophieships/fermplot-redesign/issues/409), [#410](https://github.com/sophieships/fermplot-redesign/issues/410) |
| 3 | [#411](https://github.com/sophieships/fermplot-redesign/issues/411), [#412](https://github.com/sophieships/fermplot-redesign/issues/412) |
| 4 | [#414](https://github.com/sophieships/fermplot-redesign/issues/414), [#413](https://github.com/sophieships/fermplot-redesign/issues/413) |
| 5 | [#415](https://github.com/sophieships/fermplot-redesign/issues/415) |
| 6 | [#416](https://github.com/sophieships/fermplot-redesign/issues/416) |
| 7 | [#417](https://github.com/sophieships/fermplot-redesign/issues/417), [#418](https://github.com/sophieships/fermplot-redesign/issues/418) |
| 8 | [#421](https://github.com/sophieships/fermplot-redesign/issues/421), [#419](https://github.com/sophieships/fermplot-redesign/issues/419) |
| 9 | [#420](https://github.com/sophieships/fermplot-redesign/issues/420), [#422](https://github.com/sophieships/fermplot-redesign/issues/422) |
| 10 | [#423](https://github.com/sophieships/fermplot-redesign/issues/423) |
| Post-series manual gate | [#358](https://github.com/sophieships/fermplot-redesign/issues/358) |

Only the PR 1 issues are initially `status:ready`. Later implementation issues and the manual gate
remain `status:blocked` until their predecessor PRs complete; this reflects sequencing, not missing
specification.

### PR 1 — Isolate integration tests before Alembic or pytest can write

**Goal:** Make it impossible for local integration or acceptance commands to silently mutate a
development/demo database.

**Issue group**

- Add guarded test-database lifecycle and migration commands.
- Isolate database/upload state between integration cases and document safe local operations.

**Commit plan**

1. `test(db): guard integration database setup`
   - Require `TEST_DATABASE_URL` for PostgreSQL integration/acceptance and
     `TEST_MIGRATION_DATABASE_URL` for migrations.
   - Parse DSNs without connecting. Database names must match
     `^(test|fermplot_test)(_[a-z0-9]+)?$`; always reject `fermplot`, `postgres`,
     templates, configured development/demo DSNs, and mismatched app/migration targets.
   - Never allow `CI=true` to bypass validation.
   - The wrapper exports validated values as child-process `DATABASE_URL` and
     `MIGRATION_DATABASE_URL`; Alembic explicitly prefers `MIGRATION_DATABASE_URL`.
   - Rename the existing CI service database and its DSNs/health checks to `fermplot_test`; add no
     job, matrix, schedule, or required check.
2. `chore(dev): add safe database commands`
   - Add explicit create/reset/run commands for integration and acceptance tests.
   - Add read-only development inventory and backup commands.
   - Keep destructive development reset as a separate confirmed operator action.
3. `test(db): own disposable integration state`
   - Create/reset suite-owned schema state with the owner role.
   - Use deterministic truncation/reset between cases because API workers and `SessionLocal`
     commits cannot be contained by one outer transaction.
   - Unconditionally override both `UPLOAD_STORAGE_DIR` and legacy `UPLOAD_DIR` to a per-session
     temporary directory for integration/acceptance execution, ignoring ambient values.

**Validation**

- Subprocess tests cover valid, missing, aliased, percent-encoded, query-parameter, development,
  system, mismatched, and `CI=true` DSNs; rejected DSNs open no socket.
- Direct guarded pytest and Alembic commands cannot inherit an ambient development DSN.
- Two consecutive integration runs pass, produce identical schema-only dumps, leave the documented
  suite tables empty/baselined, and leave the temporary upload directory empty.
- Existing non-integration tests still run without PostgreSQL.
- No new workflow, matrix, or schedule is introduced.

### PR 2 — Add workspace schema, ownership constraints, and legacy quarantine

**Goal:** Establish database-enforced ownership without making polluted legacy rows visible to
either restricted persona.

**Issue group**

- Add workspace/membership/direct-owner tables and initially nullable ownership columns.
- Backfill legacy records into a quarantine with no restricted-persona membership and enforce
  same-workspace relationships. API invisibility follows in PR 4.

**Commit plan**

1. `docs(data-model): lock workspace contract`
   - Record the direct/inherited/global matrix, minimum permission matrix, role split, status codes,
     lifecycle/reset/downgrade policy, and per-invariant database mechanism in `docs/contracts/`.
   - Add a per-route/method authorization inventory checked against OpenAPI.
2. `feat(data-model): add workspace ownership models`
   - Add `Workspace`, `WorkspaceMembership(is_active)`, and initially nullable direct ownership
     fields for existing models, including direct ownership for `Measurement`.
   - Defer `AuditLog.workspace_id` to PR 6 and `CorpusLoad`/`CorpusLoadItem` to PR 9.
   - Use real principal FKs and the exactly-one-principal membership constraint.
   - Add stable slugs/status and workspace-aware indexes/uniqueness.
3. `feat(migration): seed workspace roles`
   - Insert deterministic `admin`, `scientist`, `technician`, and `viewer` role rows.
   - Keep future custom roles possible; do not constrain the table to exactly four names forever.
4. `fix(db): grant migrated table privileges`
   - Run app-role repair after migrations so the app receives SELECT/INSERT/UPDATE/DELETE on
     newly migrated application tables. Keep future-table defaults at SELECT/INSERT so future
     audit partitions remain append-only until repair applies table-specific grants.
     split can update workspace and later corpus-ledger rows.
5. `docs(data-model): inventory workspace writers`
   - Inventory HTTP endpoints, services, ingestion claim scaffolding, seeds, corpus loading,
     `backfill_runs.py`, `backfill_temporal_boundaries.py`, and maintenance/reset commands.
   - Assign every writer to PR 5 or PR 6; retire obsolete scripts or require explicit operator
     workspace scope.
6. `feat(migration): quarantine legacy data`
   - Create a deterministic hidden `Legacy Quarantine` workspace.
   - Backfill every pre-workspace owned row into quarantine; do not infer intent from test-like names.
   - Grant no membership, including to the test platform admin.
   - Keep new owner fields nullable until PR 6 migrates all writers and finalizes constraints.
7. `feat(data-model): enforce workspace links`
   - Implement every composite FK/constraint trigger in the locked mechanism table, including
     derived lineage, phase anchors, raw/normalized/curated lineage, samples/assays, and reversals.
   - Lock ownership-defining lineage after its initial assignment, lock referenced rows during
     validation, and reject contradictory inherited rows during upgrade.
   - Preserve existing column-specific `SET NULL` behavior except for the locked measurement run
     deletion change to RESTRICT; test every direct-SQL negative path and delete contract.

**Validation**

- Empty and checked-in representative pre-workspace fixtures migrate successfully.
- An empty upgrade creates the four deterministic role rows and idempotent persona seeds can use them.
- Every applicable legacy row has an owner; quarantine has no restricted-persona membership.
- Every enumerated contradictory parent path fails at the database boundary with a valid
  same-workspace control.
- Existing uploads, analyses, curation, corpus loading, and maintenance writers still work while
  ownership fields are nullable; no intermediate PR is unwritable.
- A genuine app role can update new tables without an owner-role fallback.
- Workspace archival does not orphan owned data.
- Downgrade refuses any non-quarantine workspace root unless destructive mode is explicitly
  confirmed.

API-level quarantine invisibility is validated in PR 4 after read scoping exists.

### PR 3 — Resolve DB-backed workspace principals and protect global mutations

**Goal:** Provide central request context and membership authorization before endpoint scoping.

**Issue group**

- Add active-workspace principal contracts, seeded DB-backed dev personas, and registered API-key
  behavior.
- Add central authorization helpers and minimum platform-admin gates for global records.

**Commit plan**

1. `feat(seeds): add workspaces and dev personas`
   - Seed Development Sandbox, Fictional Company History, the three human dev personas, and
     memberships with stable IDs using PR 2's deterministic role rows.
   - Refuse the privileged seed unless `ENV=development`.
   - Treat the reserved personas as seed-owned: reruns converge their memberships and platform
     roles to the exact declarations, identity drift fails closed, and every reserved membership
     ID is preflighted before mutation.
   - Keep credentials/cookies development-only and seeds idempotent.
2. `feat(auth): add workspace principal context`
   - Extend schemas with nullable email, platform roles, membership roles, available workspaces,
     active workspace, and `context_required`.
   - Implement the exact `200`/`409`/`404`/`422` context contract and inactive/archive behavior.
   - Deny workspace routes to unregistered legacy API-key fallback principals.
3. `feat(dev-auth): resolve gated DB-backed personas`
   - Replace both `require_auth` and `get_current_actor` fixed-principal branches with a seeded-user
     selector gated by development, disabled auth, and `WORKSPACE_ENFORCEMENT_ENABLED`.
   - Keep the feature flag false until PR 6 closes the backend boundary.
   - Accept only explicit `true`/`false` flag values; unset defaults to false and invalid non-empty
     values fail closed.
4. `test(auth): cover workspace principal context`
   - Cover seed idempotency, principal resolution, persona gating, registered service principals,
     legacy fallback, ambiguous/malformed/stale selections, inactive memberships, archived
     workspaces, nullable email, and both auth dependencies.
5. `feat(auth): centralize workspace authorization`
   - Add scoped query/object helpers and platform-admin/global-write helpers.
   - Enforce the checked-in per-route/method permission matrix.
   - Protect global metric/unit/settings/schema mutation and make live database row counts
     platform-admin-only.
   - Leave ingestion-service metric auto-creation changes to PR 5; keep broader RBAC management in
     the respecified #186.
6. `test(authz): cover workspace role behavior`
   - Cover member/non-member, inactive membership, every minimum workspace role, platform admin,
     events/phases, mappings, reprocess, exports, and status-code rules without duplicating
     principal-context tests.

**Validation**

- `/api/auth/me` exposes only validated memberships and distinguishes both role scopes.
- Dev persona selection is impossible unless all three rollout gates are enabled.
- Development seeds cannot run outside development, and reruns remove stale grants from reserved
  personas without silently taking over drifted stable identities.
- Invalid workspace-enforcement configuration fails closed.
- Legacy fallback API keys cannot access workspace-owned records.
- Company Scientist cannot mutate shared global catalog/settings/schema surfaces.
- Table-driven tests cover every endpoint/method, role, context condition, and expected status.

### PR 4 — Scope backend read paths

**Goal:** Make every workspace-owned read non-enumerable before write paths or UI switching depend
on the new model.

**Issue group**

- Scope run/data/comparison/event/phase reads.
- Scope samples, assays, mappings, ingestion history, and analyses. Audit remains global
  platform-admin-only until PR 6 adds hash-protected workspace identity.

**Commit plan**

1. `docs(api): classify run and comparison reads`
   - Build a per-route inventory from OpenAPI with direct owner, access join, permission, and
     expected hidden-object behavior.
2. `feat(runs): scope run and comparison reads`
   - Scope run list/detail/data, events, phases, derived metrics, and comparison queries.
   - Return workspace-local totals and reject mixed/partial ID sets generically.
3. `docs(api): classify source and analysis reads`
   - Complete the route inventory for source/sample/assay/mapping/ingestion/analysis/audit reads.
4. `feat(data): scope source and sample reads`
   - Scope uploaded/source data, ingestion history, mappings, samples, assays, and normalized data.
5. `feat(analysis): scope analysis reads`
   - Scope analysis list/detail/results.
   - Keep audit list/export/verification global and platform-admin-only until PR 6.
6. `test(runs): cover scoped run reads`
   - Parameterize run/data/comparison direct-ID, list-total, mixed-ID, duplicate-ID, and partial
     enumeration cases.
7. `test(data): cover scoped source and analysis reads`
   - Cover source/sample/analysis direct-ID, list-total, and partial-enumeration cases.
   - Assert every OpenAPI route has a permission/scope classification.

**Validation**

- Every read endpoint is explicitly global, workspace-scoped, or platform-admin only.
- Restricted principals cannot list, read, count, or infer objects in another workspace.
- Mixed comparison identifiers produce no partial result or leaked count.
- Every seeded persona, including the test platform admin, receives `404` for quarantine IDs.
- Workspace users cannot list audit rows until PR 6; platform-admin global audit behavior remains.
- Single-workspace backfilled behavior remains functional for authorized callers.

**Implementation record**

PR 4 shipped as eleven atomic commits:

1. `8e4c27a docs(api): classify workspace read paths`
2. `0f4cf37 feat(runs): scope run and comparison reads`
3. `e49f48e feat(data): scope source and sample reads`
4. `6b26131 feat(analysis): scope analysis reads`
5. `84f41f1 test(reads): cover workspace isolation`
6. `14308ab fix(reads): preserve dormant rollout behavior`
7. `7734464 test(reads): cover admin context behavior`
8. `50e3eec docs(api): detail read scope contract`
9. `a1190c2 fix(compare): preserve dormant ID handling`
10. `c0fa127 test(reads): exercise related row isolation`
11. `043f307 fix(reads): harden scoped child queries`

The first adversarial pass found three gaps: duplicate comparison handling changed while enforcement
was dormant, the route inventory lacked executable access-path/permission/hidden-behavior fields,
and the PostgreSQL fixture tested hidden parents without enough successful related rows or totals.
The second fresh pass found the exact legacy missing-run response had also drifted, nullable
direct-owner children could bypass parent-only checks through PostgreSQL `MATCH SIMPLE`, and
declared hidden-object codes were not literal route behavior. The fixes preserve the exact dormant
comparison contract, filter direct-owner children explicitly, pass workspace identity into derived
lineage hashing, standardize enforced hidden reads to `{"code":"not_found"}`, validate actual route
dependencies, and exercise real visible/foreign/quarantine/nullable-owned related rows across both
seeded user personas and the multi-workspace administrator. A third fresh review returned
`READY TO MERGE` with no remaining findings.

Local validation completed with 766 non-integration tests, 72 disposable-PostgreSQL integration
tests, the full backend Ruff suite, and `git diff --check`. Remote CI was intentionally not run.

### PR 5 — Scope ingestion, curation, and every non-HTTP writer

**Goal:** Migrate all ingestion/curation and command-line writers while ownership remains nullable.

**Issue group**

- Scope upload/reprocess/ingestion/sample/assay/mapping/curation writes.
- Make every current script and synchronous ingestion claim/retry path workspace-aware.
- Amend the locked metric-identity contract so private CSV headers cannot mutate global catalog data.

**Commit plan**

1. `docs(contracts): scope unknown metrics`
   - Amend `docs/contracts/metric-identity.md` with a dated workspace-scope decision.
   - Keep global codes unique; ordinary ingestion stores unknown headers only in workspace-owned
     mappings/metadata pending platform-admin promotion.
2. `feat(ingestion): assign workspace ownership`
   - Assign upload/run/source/measurement ownership from request context.
   - Validate existing-run attachment and reprocess scope; make duplicate detection workspace-aware.
   - Keep the existing `{data_source_id}/{filename}` durable layout, owned via `DataSource`; do not
     introduce a physical workspace-directory migration.
3. `fix(ingestion): confine unknown metrics`
   - Remove unreviewed `MeasurementType` creation from ordinary ingestion.
   - Prevent slug collisions from adopting another workspace's ranges/rules/unit.
4. `feat(ingestion): preserve job workspace`
   - Persist immutable workspace on enqueue and verify it during synchronous `run_job`.
   - Directly test the currently unused `claim_next`/`run_once` scaffolding across retry.
   - Enforce mappings, raw/normalized rows, samples, and assays through same-workspace parents.
5. `feat(curation): scope correction actions`
   - Scope quality/value/remap/reversal operations and history.
   - Reject mixed-workspace measurement IDs atomically.
6. `fix(scripts): require workspace scope`
   - Update the current corpus loader minimally to require/assign workspace before PR 9 adds
     resilience.
   - Retire or add explicit operator workspace to `backfill_runs.py`,
     `backfill_temporal_boundaries.py`, seeds, and maintenance commands.
7. `test(ingestion): cover scoped writes`
   - Cover uploads, reprocess, mappings, samples/assays, in-request execution, claim/retry scaffolding,
     unknown metrics, curation/reversal, scripts, and rollback.

**Validation**

- Every writer in PR 2's inventory derives scope from server context or an explicit privileged
  operator workspace; request-body owner IDs never grant access.
- Cross-workspace attachments, reprocess, mappings, samples/assays, and curation fail atomically.
- Uploading unknown/colliding headers in two workspaces creates no global metric and shares no
  private validation rules.
- Ordinary uploads remain reprocessable in the existing durable per-data-source layout.
- Loader-generated files remain explicitly non-durable until PR 9; no PR 5 criterion claims otherwise.
- Existing PostgreSQL write/integration tests pass after the PR.

### PR 6 — Scope analysis/audit and finalize the backend boundary

**Goal:** Finish analysis and audit isolation, enforce final ownership constraints, and only then
enable development workspace enforcement.

**Issue group**

- Scope analyses/materialization and JSON input IDs.
- Add hash-versioned audit workspace identity and workspace audit views.
- Enforce non-null ownership for all final direct owners after all writers are migrated.

**Commit plan**

1. `feat(analysis): scope derived materialization`
   - Assign analysis ownership, validate run/file/JSON input IDs, and retain workspace through
     synchronous recomputation/materialization.
2. `feat(audit): add versioned workspace hashes`
   - Add nullable `workspace_id` and `hash_version SMALLINT NOT NULL DEFAULT 1`.
   - Preserve the v1 SQL function byte-for-byte; add a v2 function and trigger that includes
     workspace identity for both workspace and null-workspace global rows.
   - Update partitioned parent/model, verifier, export fieldnames/schema, and tests without rewriting
     historical row hashes.
3. `feat(audit): expose workspace audit lists`
   - Permit workspace-admin list/export of v2 rows in the active workspace.
   - Keep global list/verification platform-admin-only; never claim filtered-chain verification.
4. `feat(migration): enforce workspace ownership`
   - Verify the writer inventory has no nullable-output path, then make final direct-owner columns
     non-null except the intentionally nullable audit workspace.
5. `chore(dev): enable workspace enforcement`
   - Set `WORKSPACE_ENFORCEMENT_ENABLED=true` in development configuration only after the final
     constraints and read/write inventories pass.
6. `test(analysis): cover analysis and audit`
   - Cover analysis/materialization, historical v1, v2 workspace, v2 null-workspace global, deleted
     targets, export, tampering, rollback, and final non-null writer behavior.

**Validation**

- Every current HTTP/service/script writer succeeds with final non-null ownership enabled.
- Cross-workspace analysis inputs fail atomically; recomputation retains its original workspace.
- A chain containing v1, v2 workspace, and v2 global rows verifies; tampering with v2 workspace
  identity fails.
- Workspace audit listing exposes only v2 rows for the active workspace and never claims full-chain
  proof.
- The development feature flag cannot be enabled successfully against an incomplete schema/writer
  inventory.

### PR 7 — Connect frontend identity and safe workspace switching

**Goal:** Replace placeholder identity and safely switch context only after backend reads/writes are
fully isolated.

**Issue group**

- Extend auth/client contracts and snapshot workspace context per request.
- Replace static profile UI, add switching, and eliminate stale state/in-flight leaks.

**Commit plan**

1. `feat(auth-ui): use workspace principal`
   - Extend Zod/auth-provider contracts for nullable email, platform roles, memberships,
     `context_required`, and active workspace.
   - Send `X-Workspace-ID` through the central API client, captured when each request starts.
   - Do not add the header only to the currently unwired `setupDefaultInterceptors`; either wire only
     the workspace interceptor or place the header directly in `client.ts`.
   - Leave dormant bearer/CSRF interceptors disabled unless their unsupported auth behavior is
     separately implemented.
   - Persist selection per principal only after server revalidation.
2. `feat(nav): replace placeholder identity`
   - Render real principal/workspace details and honest loading/error/unauthenticated states.
   - Hide the email row when the principal email is null.
   - Remove Account/Billing/Logout affordances that do not work.
3. `feat(workspaces): add accessible switching`
   - Add keyboard-accessible switching for multi-membership principals.
   - Hide the switcher for single-membership principals.
4. `fix(workspaces): clear stale workspace state`
   - Include workspace in React Query keys and clear/partition caches.
   - Reset/remount direct-fetch `useState` views such as runs/comparison.
   - Extend `RequestConfig`/the API client to accept a caller `AbortSignal`; use it consistently
     instead of copying the comparison view's request-sequence workaround.
   - Abort in-flight requests and discard late responses in every direct-fetch view.
   - Clear workspace-owned run IDs from URL/local selection before refetching.
5. `feat(dev-auth): add persona selector`
   - Add an explicitly development-only selector backed by the server-gated seeded users.

**Validation**

- Sidebar identity matches `/api/auth/me`; no placeholder profile remains.
- An actual outbound view request carries `X-Workspace-ID` and does not acquire an unintended
  bearer/CSRF header.
- A late response from the previous workspace cannot render after switching.
- URL/query/cache/local state contains no unauthorized prior-workspace IDs after switching.
- Single-workspace and development-only persona behaviors match the contract.

### PR 8 — Add company-scale run discovery and bounded comparison cohorts

**Goal:** Search and filter 1,000 runs without loading or hiding all but the first 50.

**Issue group**

- Preserve and expose filterable company metadata; add exact query/facet/index contracts.
- Build paginated run-library and comparison-cohort interfaces with a locked 12-run maximum.

**Commit plan**

1. `feat(synth-data): emit discovery metadata`
   - Add manifest schema version, campaign, generator revision, and every locked discovery field to
     generated entries.
2. `feat(runs): persist discovery metadata`
   - Update the already workspace-aware loader to preserve every field in `run_metadata`.
   - Expose typed `RunSummary` fields extracted in the list query; do not add synthetic-only
     relational columns or issue per-row detail requests.
3. `feat(runs-api): add workspace filters`
   - Implement the exact parameters, null/tag behavior, fixed sort, offset/limit, and facet schema
     from the locked discovery contract.
   - Implement list/facets without N+1 queries.
4. `perf(db): index discovery queries`
   - Add workspace/date/status indexes and only evidence-backed JSON expression/GIN indexes.
   - Record representative `EXPLAIN` output; measure a baseline before setting budgets.
5. `test(runs): add discovery fixture factory`
   - Add one reusable lightweight factory that creates at least 51 workspace-owned runs.
   - PR 10 consumes this factory rather than defining a duplicate acceptance fixture.
6. `feat(runs-ui): paginate and filter the run library`
   - Move search/filtering from the first client page to server query state.
   - Preserve selections across pages where safe and show selected/total counts.
7. `feat(compare-ui): select bounded cohorts`
   - Search the full workspace but lock submission to 12 visible runs.
   - Use the 25-run fixture to test discovery/cohort selection, not a 25-run API request.
   - Update documentation that currently implies 25 simultaneous comparisons.
8. `fix(runs-api): harden discovery values`
   - Treat decimal/out-of-range seeds, malformed scale values, and non-string tag arrays as missing
     instead of allowing casts or response validation to fail.
   - Lock seed projection/filtering to signed `BIGINT`, group numeric facets by normalized numeric
     values, reject non-finite scale bounds, and keep ORM index metadata aligned with the migration.
9. `fix(runs-ui): preserve scoped selections`
   - Ignore stale off-page AG Grid nodes, clear discovery query state across workspace switches,
     and expose comparison-limit recovery guidance as visible accessible text.
10. `test(runs-ui): cover later-page actions`
    - Exercise later-page detail links and propagation into the comparison selector, in addition to
      paging and cross-page selection state.

**Validation**

- A small generated campaign round-trips every advertised field through manifest → loader →
  `run_metadata` → typed run summary.
- A run beyond the first 50 can be found, selected, opened, and compared.
- Exact filter, tag, null, sort, pagination, facet ordering/bounds, and workspace-local totals are
  contract-tested without per-run query loops.
- Paging/filtering does not silently lose valid selections.
- Malformed discovery metadata is counted as missing without breaking list, facet, filter, or index
  queries; numerically equivalent facet values share one bucket.
- Workspace switches clear metadata filters from the previous scope.
- UI and backend both enforce 12 comparison runs; raising the cap is separate measured work.

### PR 9 — Add corpus identity, resilient loading, and reproducible bootstrap commands

**Goal:** Make the existing generator/loader operator-safe and workspace-aware without describing
local database mutations as source commits.

**Issue group**

- Add corpus-level identity, load ledger, durable artifacts, dry-run, and crash-safe resumption.
- Define exact Development Sandbox and Company History bootstrap recipes.

**Commit plan**

1. `feat(synth-data): add corpus manifest identity`
   - Extend PR 8's manifest schema with `corpus_run_key`, deterministic corpus fingerprint,
     expected run count, and artifact checksums.
   - Keep the 1,000-run artifacts generated and ignored by git.
2. `feat(synth-loader): add workspace load ledger`
   - Add `CorpusLoad` and per-entry `CorpusLoadItem`, require explicit operator workspace/actor, and
     persist canonical identity/progress.
   - Use database uniqueness/locking and per-run atomic commits that survive a crash between data
     commit and progress reporting.
   - Reject a different corpus fingerprint under the same load identity.
3. `feat(synth-loader): add dry-run and resume`
   - Validate manifest, artifacts, metric coverage, and target workspace without any DB/storage write.
   - Never call `seed_metrics`; metric readiness/promotion is a separate platform-admin prerequisite.
   - Ensure dry-run creates no ledger, directories, metrics, files, or audit rows.
   - Report created/skipped/failed counts and resumable failure context.
4. `feat(synth-loader): retain source artifacts`
   - Copy source CSV/truth metadata into the existing durable per-data-source upload layout.
   - Reconcile DB/file orphans because filesystem and database commits are not atomic.
5. `chore(demo-data): define curated sandbox recipe`
   - Check in a heterogeneous manifest adapter for the exact eight locked v1/v2 Development Sandbox
     runs, stable names/tags/order/count/checksums, and expected inventory.
6. `chore(demo-data): add company bootstrap`
   - Adopt the 12-run preview into the full corpus by stable key and end with exactly 1,000 runs.
   - Force the documented ignored output root and refuse paths not confirmed by `git check-ignore`.
   - Record generator revision, corpus fingerprint, run/measurement counts, and load summary.
7. `chore(demo-data): add confirmed reset command`
   - Implement the locked reset order, dry-run inventory, typed confirmation, ledger cleanup,
     durable-file reconciliation, and preservation of identities/audit rows.

**Validation**

- Dry-run produces no database, ledger, metrics, or storage changes.
- Preview→full and full→preview both end with exactly 1,000 runs and no duplicate sources/events/
  samples/assays/files.
- Two concurrent loaders, sparse failures, crash-before-commit, and crash-after-data-before-reporting
  resume without duplicates.
- Re-running a completed fingerprint is idempotent; conflicting fingerprints fail clearly.
- Deleting generated working artifacts does not break retained-source reprocessing.
- Reset→bootstrap→reset→bootstrap produces exact DB/storage counts while preserving identities and
  the global audit chain.
- Developer sees exactly eight sandbox runs; Company Scientist sees exactly the selected 12/1,000
  company state; quarantine/test artifacts remain absent.

### PR 10 — Add essential local acceptance coverage and operator runbook

**Goal:** Preserve the critical isolation/discovery guarantees locally without running the full
company corpus in CI.

**Issue group**

- Add an isolated, lightweight multi-persona acceptance target.
- Publish the rebuild/runbook and make the post-series manual full-corpus review in #358 executable.

**Commit plan**

1. `test(acceptance): add isolated persona workflow`
   - Run only against the guarded test database.
   - Reuse PR 8's 51-run factory across two workspaces and all four workspace roles.
   - Verify direct/list isolation, upload plus claim/retry, mappings, sample/assay, curation/reversal,
     analysis/materialization, workspace audit, global mutation denial, quarantine, facets/totals,
     comparison, and beyond-first-page discovery.
   - Use frontend mocks/controlled requests for cache-switch and late-response tests.
2. `chore(test): add one local acceptance command`
   - Add a Make target/script outside the default heavy CI path.
   - Print prerequisites and reject development/demo database URLs.
   - Keep small security tests in their existing suites.
3. `docs(demo): publish workspace demo runbook`
   - Document test DB setup, backup/quarantine/reset, persona switching, preview/full bootstrap,
     acceptance, exact inventory checks, orphan recovery, and downgrade refusal/destructive mode.

**Post-series manual rollout gate — existing issue #358**

- Run only after PRs 1–10 merge and the local acceptance command passes.
- Generate/load the full corpus into the Fictional Company History workspace.
- Perform human visual/scientific/product review and record results as an issue comment.
- File only valid findings as follow-up issues; no documentation commit is required when there are
  no additional findings.

**Validation**

- One local command exercises the representative cross-feature boundary against only the test DB.
- Two consecutive acceptance runs return the test DB/storage to the exact documented baseline and
  cannot change user-facing demo workspace counts.
- A contributor can rebuild both demo workspaces from checked-in instructions/generated artifacts.
- No new scheduled workflow, nightly job, CI matrix, or required check is introduced.

**Implementation result (2026-07-17):** PR #434 added a fail-closed `make acceptance` command,
an exact checked-in 39-node backend coverage contract, and four controlled frontend test files
(77 cases). Each invocation validates explicit disposable DSNs, uses runner-owned temporary upload
storage, executes two complete passes, compares the migrated table/sequence and storage baseline
after each backend pass, and resets the disposable database on every exit path. The operator
runbook records exact sandbox/preview inventories, persona review, quarantine inspection,
preview/full bootstrap behavior, orphan recovery, and destructive downgrade refusal. No CI or
scheduled path changed. Adversarial review added the literal case-identity contract, malformed and
ambiguous selector cases, backend comparison-cap coverage, explicit quarantine facet assertions,
and accurate absent-full-corpus dry-run wording.

## Merge and Rollout Rules

- Merge PRs in order.
- PR 1 is a safety prerequisite.
- PRs 2–6 form the backend security boundary. `WORKSPACE_ENFORCEMENT_ENABLED` stays false until
  PR 6 finalizes ownership; PR 7 cannot expose switching before that.
- Do not load the full company corpus into the shared development database before PR 9 merges and
  PR 10's local acceptance command passes.
- Each PR includes tests for its own contract; PR 10 composes the representative local
  cross-feature set without adding CI work.
- Existing rows are quarantined, not heuristically cleaned or shown to restricted personas.
- Generated 1,000-run artifacts remain outside git; generator/manifest/load-ledger identity provides
  reproducibility.

## Essential Acceptance Checklist

- [ ] Developer lists only curated Development Sandbox runs.
- [ ] Company Scientist lists only Fictional Company History runs.
- [ ] Legacy Quarantine is API-invisible to all seeded personas, including the platform admin.
- [ ] Hidden and mixed-workspace IDs return generic `404` without partial data/counts.
- [ ] Visible but role-forbidden operations return `403`; malformed requests return `422`.
- [ ] Cross-workspace upload attachment, comparison, curation, and analysis fail atomically.
- [ ] New objects, synchronous ingestion jobs, and claim/retry scaffolding retain workspace identity.
- [ ] Company Scientist cannot mutate global catalog/settings/schema surfaces.
- [ ] Workspace switching clears caches, direct-fetch state, in-flight responses, and URL IDs.
- [ ] A run beyond the first 50 can be discovered and compared.
- [ ] Comparison selection is capped at 12.
- [ ] Repeated integration/acceptance runs do not alter demo workspace counts.
- [ ] Preview/full loads share stable run keys, end at exactly 1,000 runs, and are fingerprinted,
  concurrent-safe, resumable, idempotent, and durable.
- [ ] Explicitly versioned v1, v2 workspace, and v2 global audit rows verify under the global chain.
- [ ] Full generated corpus artifacts are not committed to git.

## Deferred Until Open-Source Release

- nightly or scheduled full-corpus jobs;
- expanded GitHub Actions matrices and automatic browser performance budgets;
- full-corpus migration/load benchmarks on every PR;
- production OIDC/JWT login beyond local development personas;
- complete RBAC management/UI from #186;
- organization-level ownership;
- per-workspace/per-principal rate-limit keys; current IP keys are acceptable for local personas;
- PostgreSQL row-level security, unless implementation review finds application and constraint
  scoping insufficient.

The limited-CI decision is sound for this private development stage. The important caveat is that
small authorization/migration regressions should continue to run in the existing suites, and PR 1
may need a minimal edit to the existing integration job's database name/environment so its safety
guard works. That maintenance does not add CI minutes in the way a new job or schedule would. The
full-corpus and cross-feature acceptance workflow remains explicitly local/manual until open-source
release resources are available.

## Final Crosscheck Follow-up

The post-series native/Fable crosscheck found two release-blocking operator defects and several
smaller correctness gaps that per-PR review had not exposed. The final fix PR therefore:

- accepts any Alembic head descended from the workspace-enforcement boundary and fails startup on
  every migration error;
- restricts demo bootstrap/reset to `ENV=development`, the two stable active workspaces, and each
  profile's intended target;
- makes backup preserve the exact password-free libpq target semantics from `DATABASE_URL`,
  including Unix sockets and query routing, and serializes reset with corpus loading;
- makes foreign and unknown phase-event IDs indistinguishable;
- records metric-catalog activation changes for reversible migration and keeps ongoing collision
  policy in explicit metric seeding;
- deterministically repairs missing or mismatched ingestion-job workspace snapshots, fails closed
  on malformed non-object details, auto-populates snapshots on new inserts, and preserves exact
  historical snapshot values on downgrade;
- fails the local acceptance profile on skips; and
- closes the confirmed frontend header, stale-detail/event, and collapsed-selection gaps.

The crosscheck's claim that the acceptance baseline assertion was vacuous was rejected after source
and runtime verification: the child session cleanup is the mechanism under test, while the parent
independently compares the resulting revision, all public table counts, sequence state, and upload
directory. The 1,000-run human scientific/visual gate, production authentication/RLS, production
rollout locking/index strategy, and a future timezone-independent audit hash version remain
explicit follow-up work.

For databases that had already applied the original 0012 migration before this fix, 0013 records
the only recoverable downgrade policy: currently inactive legacy collision rows are treated as
having been deactivated by 0012. Fresh upgrades record exact pre-upgrade activity, so rows that
were already inactive remain inactive after a round trip.

The final PR's adversarial passes added explicit historical-upgrade coverage rather than testing
only a fresh migration chain. That coverage includes wrong top-level, wrong worker, disagreeing
dual-form, missing, and explicit-JSON-null workspace snapshots; temp-table shadowing; preservation
of post-upgrade job progress during downgrade; and the absence of the metric activation ledger on
an already-applied original 0012 database. Backup tests likewise cover Unix-socket targets, libpq
query routing, single decoding of authority passwords, and rejection of secret-bearing query
parameters that would otherwise appear in process arguments.
