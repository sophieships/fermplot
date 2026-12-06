# Workspace Ownership and Authorization Contract

**Status:** Locked on 2026-07-17
**Implementation series:** `#424`
**Schema issues:** `#409`, `#410`

## Boundary

Workspaces, not users or organizations, own private product data. Users and
integrations receive access through active workspace memberships. The
[system identity](workspace-writer-inventory.md#system-commands) has separate authority
for response jobs. Metric
definitions, metric revisions, units, organisms, species, platform roles, system settings,
and analysis convention versions remain global reference records.

A deployment serves one organization, and its workspaces are that organization's teams.
The global records and the platform admins belong to the whole deployment. fermPlot does
not use PostgreSQL row-level security. A hosted service gives each customer its own
deployment and database, and the owner columns below stay. Custom role administration is
not built.

## Direct and Inherited Ownership

| Record | Ownership |
| --- | --- |
| `Workspace` | Root |
| `Experiment` | Direct `workspace_id` |
| `ExperimentAnalysisPlanRevision` | Direct `workspace_id`, matching its experiment and authored change |
| `Run` | Direct `workspace_id` |
| `UploadedFile` | Direct `workspace_id` |
| `DataSource` | Direct `workspace_id` |
| `Measurement` | Direct `workspace_id` |
| `MeasurementChannel` | Direct `workspace_id` |
| `MeasurementPointOverride` | Direct `workspace_id` |
| `AcquisitionSourceSegment` | Direct `workspace_id`, matching the acquisition and source |
| `AnalysisRun` | Direct `workspace_id` |
| `CurationAction` | Direct `workspace_id` |
| `CurationReplayOutcome` | Direct `workspace_id` |
| `AuditLog` | Nullable direct owner |
| `CorpusLoad`, `CorpusLoadItem` | Direct owner |
| Run metrics, analysis results, events, phases, ingestion jobs, mappings, raw/normalized measurements, samples, assays | Inherit through their direct-owner parent |
| Metrics, metric revisions, units, organisms, species, roles, system settings, identity principals | Global |
| `analysis_convention_versions` | Global |

Directly owned workspace product rows require an owner at insert. An `AuditLog` entry
may have no owner for a platform event or a refusal before a workspace is established.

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
| Workspace admin | All workspace actions plus workspace audit list/export |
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
- scoped lookup of a hidden or mixed-workspace object: generic `404`;
- insufficient workspace role: `403 workspace_permission_denied`. A route can check
  this before looking up the object, so this response reveals no object existence.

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
| Analysis plan revision → experiment and authored change | Composite FKs, with the change link deferred |
| Source → run/upload | Composite FKs |
| Measurement → optional run/upload | Composite FKs |
| Analysis run → optional run/upload | Composite FKs |
| Run metric → run | FK plus immutable owner key |
| Derived metric → same run/workspace analysis run/result | Constraint trigger |
| Phase → start/end events | Constraint trigger |
| Raw measurement → job/source | Constraint trigger |
| Normalized measurement → raw/job/source/mapping | Constraint trigger |
| Curated measurement → normalized source/run/workspace | Constraint trigger |
| Measurement channel → run/source/job/acquisition/segment | Composite FKs naming the same workspace, run and source; deleting the source or the job deletes the channel |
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

An unowned curated measurement is rejected at insert; there is no grandfathered
NULL-owner lineage link. Explicitly owned or run-linked curated rows must match
the normalized source.

## Lifecycle, Reset, and Rebuild

Workspace status is one of `active`, `archived`, or `quarantined`. Ordinary APIs
never delete a workspace. `Legacy Quarantine` has a stable identifier, no
memberships, and is available only to direct operator inspection.

Demo reset preserves workspace, identity, membership, platform role, and audit
records. It deletes workspace content in the documented dependency order after a
dry-run inventory. Before the delete, it reads the files the workspace's
uploaded-file rows name (the original upload and any synthetic truth file) and the
ids of its data sources. After the delete commits, still under the whole-volume
exclusion, it removes those files, each data source's directory, and each
directory whose corpus marker names the workspace and that directory.

The frozen baseline has no downgrade. `downgrade()` refuses; a disposable local
database is recreated with `make dev-db-rebuild`, and a durable one is restored
from backup. Undoing workspace ownership on an existing database is a rebuild or
a restore, never a reversal.

All constraints and duties here are installed by the frozen baseline
`pre_user_20260827_01`; see `docs/pre-v0-1-migration-policy.md`.

## Metric Identity Amendment

This contract amends the pre-workspace auto-creation rule in
`metric-identity.md`: ordinary workspace ingestion must not create a global
`MeasurementType` for an unknown private CSV column. It records an unresolved
workspace mapping until a platform admin promotes the definition.

## Acquisition ownership amendment (2026-09-05)

Acquisitions and acquisition source segments are private run-owned product data.
Both record a non-null workspace and run. Composite foreign keys enforce the
acquisition's run owner and the segment's acquisition/source owners; database
lineage guards reject source-kind, run, source-channel, and observation-origin
contradictions. Recorded identities and segment assignments are immutable.
Observation rows propagate these links across raw, normalized, curated, and assay
storage. Unresolved historical NULL links remain unresolved evidence rather than
an implicit cross-source acquisition. Global metric and unit ownership is unchanged.

## Schema documentation amendment (2026-10-11)

`GET /api/docs/schema` returns the live database schema and requires the platform
admin role, like `GET /api/docs/schema/tables`. Any signed-in principal, including an
anonymous demo visitor, could read it before.

## Reverser link deletion amendment (2026-11-07)

Decided 2026-11-07 for #1820. `reversed_by_action_id` keeps `SET NULL`, but a reversed
action must name its reverser at commit (`docs/contracts/measurement-rw.md`,
"Reversal"). Deleting a reversal while the action it reversed remains is refused;
deleting a workspace's actions together still commits.

## Membership in an inactive workspace (2026-11-08)

Decided 2026-11-08 for #1938, as arch spec #1372 (T6) proposed. Corpus replacement
archives a workspace (`db/corpus/replace.py`), and a grant could still add or reactivate
a member there. A membership is active only in an `active` workspace. A platform admin's
grant, re-role or reactivation in an archived or quarantined workspace answers
`404 workspace_not_found` and writes nothing, and access-request approval skips an
example workspace that is not active, as it skips a missing one.
`fermplot_guard_membership_workspace_status` refuses, under a share lock on the
workspace row, any write that leaves a membership active in a workspace that is not
active. Deactivating a membership stays allowed in every workspace, and archiving a
workspace does not check its memberships.
