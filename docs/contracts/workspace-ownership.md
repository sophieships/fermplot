# Workspace ownership and authorization

Isolation, role permissions, request scoping, and database lineage invariants for workspace-owned product data.

## Deployment boundary

One fermPlot deployment serves one organization, and its workspaces are teams within that organization. Workspaces own private product data (`Experiment`, `Run`, `Vessel`, `UploadedFile`, `DataSource`, `Measurement`, `MeasurementChannel`, `MeasurementPointOverride`, `Acquisition`, `AcquisitionSourceSegment`, `AnalysisRun`, `CurationAction`, `CurationReplayOutcome`, `Artifact`, `Board`, `ReportPublication`, `CommandReceipt`, `Job`, `CorpusLoad`). Global catalog and platform records (`measurement_types`, `units`, `organisms`, `species`, `roles`, `system_settings`, `analysis_convention_versions`, and identity principals) are shared deployment-wide. `AuditLog` carries a nullable `workspace_id` (`NULL` for platform events and pre-workspace refusals).

fermPlot does not use PostgreSQL row-level security or per-organization catalogs and settings. Isolating untrusted organizations requires separate deployments and databases per customer. A shared multi-organization database requires row-level security on each table plus organization-scoped catalogs and settings. Keeping `workspace_id` on directly owned tables preserves that migration path without paying that cost today.

## Membership and roles

A `WorkspaceMembership` links one active/inactive user or service principal to one workspace and one built-in role. A membership is active only in an `active` workspace (`fermplot_guard_membership_workspace_status` refuses activating a membership in an archived or quarantined workspace; deactivating stays allowed). Platform roles (`UserRole`, `ServicePrincipalRole`) are independent of workspace roles; workspace roles never confer platform administration.

| Role | Minimum permission |
| --- | --- |
| `viewer` | Workspace reads |
| `technician` | Viewer plus upload, reprocess, mapping, event, phase, sample, assay, artifact, and board writes |
| `scientist` | Technician plus curation, reversal, experiment planning/analysis, credential minting, and report publication |
| `admin` (workspace) | All workspace actions, archival, workspace credential revocation, and workspace audit trail |
| `admin` (platform) | Global catalog, settings, schema docs (`GET /api/docs/schema*`), user administration, and global audit trail |

The internal [system identity](../../GLOSSARY.md#workspaces-and-identity) is confined to automated response refresh jobs and has no API key or workspace membership.

## Request scoping and outcomes

`X-Workspace-ID` is the sole workspace selector; request bodies never choose an owner.

- Malformed UUID → `422`.
- Multiple active memberships with no `X-Workspace-ID` → `409 workspace_context_required`.
- Unknown, inactive, archived, quarantined, or non-member workspace → generic `404`.
- Scoped lookup of a hidden or cross-workspace object → generic `404`.
- Insufficient workspace role → `403 workspace_permission_denied` (routes can return this before object lookup without revealing object existence).

Every exposed OpenAPI operation is classified in `docs/contracts/workspace-route-permissions.json` and `docs/contracts/workspace-read-scopes/`. Contract conformance tests fail when routes drift from those manifests.

## Database-enforced lineage

PostgreSQL enforces same-workspace lineage via composite `(id, workspace_id)` foreign keys for direct-owner links and deferrable constraint triggers (locking referenced rows and schema-qualifying `public` relations) for multi-hop inherited lineage. Application checks improve error messages and are never the sole enforcement.

- Ownership-defining lineage keys are immutable after initial assignment.
- `Measurement.run_id` uses `ON DELETE RESTRICT`; experiment, upload, analysis, and reversal links preserve `SET NULL` semantics, except that deleting a reversal while its target curation remains `reversed` is refused.
- Acquisitions and acquisition source segments carry non-null `(workspace_id, run_id)` and immutable source-kind/channel lineage.

## Lifecycle and demo reset

Workspace status is `active`, `archived`, or `quarantined`. Ordinary APIs never delete a workspace. Demo reset preserves workspace, identity, membership, platform role, and audit rows while deleting workspace product rows and their retained/uploaded/corpus files under whole-volume exclusion.

## Audit trail

Commands stage append-only `audit_logs` rows with their changes; an accepted command that changes nothing adds no entry, while refused system commands and pre-workspace refusals record refusal entries. The application database role holds `INSERT` and `SELECT` privileges on `audit_logs` and its partitions, with no `UPDATE` or `DELETE`.

Audit entries use no in-database hash chain. Chain-head locking serialized concurrent writes (see [audit-contention.md](../performance/audit-contention.md)) without stopping a database-privileged actor from recomputing hashes. Tamper evidence against database administrators requires signed copies outside the database.
