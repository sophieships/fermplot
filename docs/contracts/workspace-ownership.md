# Workspace Ownership and Authorization Contract

**Status:** Locked on 2026-07-17
**Implementation series:** `#424`
**Schema issues:** `#409`, `#410`

## Boundary

Workspaces, not users or organizations, own private product data. Users and
service principals receive access through active workspace memberships. Metric
definitions, metric revisions, units, platform roles, and system settings remain
global reference records.

Organization ownership, PostgreSQL row-level security, production login, and
custom role administration are outside this series.

## Direct and Inherited Ownership

| Record | Ownership |
| --- | --- |
| `Workspace` | Root |
| `Experiment` | Direct `workspace_id` |
| `Run` | Direct `workspace_id` |
| `UploadedFile` | Direct `workspace_id` |
| `DataSource` | Direct `workspace_id` |
| `Measurement` | Direct `workspace_id` |
| `AnalysisRun` | Direct `workspace_id` |
| `CurationAction` | Direct `workspace_id` |
| `AuditLog` | Nullable direct owner in PR 6 |
| `CorpusLoad`, `CorpusLoadItem` | Direct owner in PR 9 |
| Run metrics, analysis results, derived metrics, events, phases, ingestion jobs, mappings, raw/normalized measurements, samples, assays | Inherit through their direct-owner parent |
| Metrics, metric revisions, units, roles, system settings, identity principals | Global |

PR 2 introduces nullable ownership for compatibility. PR 6 makes the direct
owners non-null after every writer has been migrated.

`Measurement` keeps direct ownership because manual measurements may have
neither a run nor a file. Its optional run/file links must match its workspace.
Deleting a run is restricted while dependent measurements exist.

## Membership and Roles

`WorkspaceMembership` references one workspace and one role, is independently
active/inactive, and references exactly one principal: a user XOR a service
principal. Unique constraints prevent duplicate user or service memberships in
one workspace.

The deterministic built-in role names are `admin`, `scientist`, `technician`,
and `viewer`. These shared platform/workspace role rows are inserted only when
absent; a migration never overwrites an existing role description. The role
table remains extensible.

| Role | Minimum permission |
| --- | --- |
| Viewer | Workspace reads |
| Technician | Viewer plus upload, reprocess, mapping, event, phase, sample, and assay writes |
| Scientist | Technician plus analysis, materialization, curation, and reversal |
| Workspace admin | All workspace actions plus workspace audit list/export after PR 6 |
| Platform admin | Global catalog/settings/schema writes and global audit verification |

Platform roles continue to use `UserRole` and `ServicePrincipalRole`.
Workspace roles never imply platform administration.

## Request Outcomes

`X-Workspace-ID` is the sole request workspace selector.

- malformed UUID: `422`;
- multiple active memberships without a selection: `409` with
  `workspace_context_required`;
- unknown, inactive, archived, quarantined, or non-member workspace: generic
  `404`;
- hidden or mixed-workspace object: generic `404`;
- visible object without sufficient permission: `403`.

The server derives ownership from the resolved request context. A request body
cannot choose a different owner.

Every OpenAPI operation is classified in
`workspace-route-permissions.json`. A contract test fails when an operation is
added or removed without updating that inventory.

## Database Invariants

Direct-owner parents expose unique `(id, workspace_id)` targets. Composite FKs
enforce simple same-workspace links; deferrable constraint triggers enforce
lineage that spans several inherited tables.

| Relationship | Mechanism |
| --- | --- |
| Run → experiment | Composite FK |
| Source → run/upload | Composite FKs |
| Measurement → optional run/upload | Composite FKs |
| Analysis run → optional run/upload | Composite FKs |
| Run metric → run | FK plus immutable owner key |
| Derived metric → same run/workspace analysis run/result | Constraint trigger |
| Phase → start/end events | Constraint trigger |
| Raw measurement → job/source | Constraint trigger |
| Normalized measurement → raw/job/source/mapping | Constraint trigger |
| Curated measurement → normalized source/run/workspace | Constraint trigger |
| Sample → run/source/event | Constraint trigger |
| Assay → run/sample/source/materialized measurement | Constraint trigger |
| Curation reversal → original action | Composite self-FK |

Application checks may improve error messages but are never the only
same-workspace enforcement. Ownership-defining lineage keys are immutable after
their initial assignment; the nullable transitional `Measurement.run_id` and
normalized mapping may be assigned once. Mutable phase anchors and optional
provenance links remain database-validated against that fixed owner. Trigger
reads lock referenced rows so a competing parent update cannot create write
skew. The migration validates existing inherited lineage and fails with the
first contradictory row instead of grandfathering invalid data.
Runtime trigger queries schema-qualify every relation as `public` so an
application role cannot bypass checks with temporary-table name shadowing.

Composite foreign keys preserve the pre-workspace column-specific `SET NULL`
behavior for experiment, upload, analysis, and reversal links. The sole locked
deletion change is `Measurement.run_id`, which uses `RESTRICT`.

Until PR 6 makes ownership non-null, a legacy curated measurement with both
`run_id` and `workspace_id` unset may retain its normalized lineage link.
Explicitly owned or run-linked curated rows must match the normalized source.

## Lifecycle, Reset, and Downgrade

Workspace status is one of `active`, `archived`, or `quarantined`. Ordinary APIs
never delete a workspace. `Legacy Quarantine` has a stable identifier, no
memberships, and is available only to direct operator inspection.

Demo reset preserves workspace, identity, membership, platform role, and audit
records. It deletes workspace content and durable files in the documented
dependency order after a dry-run inventory.

Downgrade is allowed when no non-quarantine workspace root exists. Even an empty
non-quarantine workspace blocks downgrade unless the operator sets the explicit
destructive flag and types the ownership-loss confirmation documented by the
migration.

#### Delivery amendment (2026-07-24)

This amendment supersedes the future-tense delivery language above. The PR 1–10
series shipped as GitHub PRs #425–#436 and merged on 2026-07-17. Read every
"PR N will/introduces/makes" statement in this document as delivered:

- Direct-owner columns are non-null in production shape via
  `0010_enforce_workspace_ownership` (PR 6 / #430) across `experiments`, `runs`,
  `uploaded_files`, `data_sources`, `measurements`, `analysis_runs`,
  `curation_actions`.
- `AuditLog` carries its nullable direct owner and hash-v2 rows via
  `0009_workspace_audit_hashes` (PR 6 / #430).
- `CorpusLoad` / `CorpusLoadItem` exist with direct ownership via
  `0012_corpus_load_ledger` (PR 9 / #433).
- The transitional allowance in "Until PR 6 makes ownership non-null" no longer
  applies; unowned curated rows now fail the migration rather than being tolerated.

The decisions themselves are unchanged and remain locked.

#### Rolling baseline amendment (2026-08-17)

The delivered workspace behavior previously attributed to revisions `0006` through
`0013` is now created atomically by the single mutable pre-user baseline,
`pre_user_20260817_01`. This changes construction history only. Non-null direct owners,
same-workspace lineage, hash-v2 audit identity, corpus ownership, hidden-object
behavior, and database enforcement remain unchanged. While the repository has no
external users or irreplaceable database, stale local revisions must be rebuilt with
`make dev-db-rebuild`; no ownership-loss downgrade exists.

## Metric Identity Amendment

This contract amends the pre-workspace auto-creation rule in
`metric-identity.md`: ordinary workspace ingestion must not create a global
`MeasurementType` for an unknown private CSV column. It records an unresolved
workspace mapping until a platform admin promotes the definition.
