# Workspace Writer Inventory

**Status:** Locked on 2026-07-17
**Schema boundary:** `docs/contracts/workspace-ownership.md`

This inventory assigns every database writer the duty by which it supplies or
derives workspace ownership. Reference-catalog writers are listed because they
require platform-admin authorization even though their rows stay global.

Paths in the tables are relative to `backend/`.

## HTTP Writers

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/upload.py` | Uploaded file, run, source, ingestion job, raw/normalized/curated measurements, mapping | Resolve request workspace once and propagate an immutable snapshot through the pipeline |
| `app/api/endpoints/ingestion.py` | Reprocess job state and downstream ingestion rows | Derive workspace from the source; reject mixed/hidden source IDs |
| `app/api/endpoints/metric_mappings.py` | Mapping confirmation/remap and reprocessing | Derive from the source and enforce technician membership |
| `app/api/endpoints/runs.py` | Run events, phases, derived-metric recomputation, run rename, run archive | Derive the workspace from the run for events, phases, materialization, rename, and archive |
| `app/api/endpoints/samples.py` | Samples and assay results, optional curated measurement | Derive from run/sample context and validate all optional lineage |
| `app/api/endpoints/curation.py` | Curation ledger and curated measurement corrections | Bind action and reversal to the resolved workspace |
| `app/api/endpoints/analysis.py` | Analysis run/results and derived outputs | Bind analysis execution to a workspace and validate all input IDs |
| `app/api/endpoints/metrics.py` | Global metric definitions/revisions/review state | Platform-admin gate; private ingestion never auto-creates rows |
| `app/api/endpoints/units.py` | Global unit definitions | Platform-admin gate |
| `app/api/endpoints/settings.py` | Global system settings | Platform-admin gate |
| `app/api/endpoints/docs.py` | Generated schema documentation artifacts | No workspace owner; platform-admin gate for build |
| `app/api/endpoints/api_tokens.py` | Delegated credentials, their scope rows and fixed-run grants | Bind every credential to the active workspace and the calling human; a fixed-run grant carries the same workspace through composite foreign keys |
| `app/api/endpoints/screening_imports.py` | Retained screening file, import batch and its normalized items | Resolve the request workspace once and stamp it on the uploaded file, the batch and every item |
| `app/api/endpoints/report_exports.py` | Report export requests (through `app/services/report_exports.py`) | Resolve the request workspace once, require the publication to be visible in it, refuse without a fresh compatible worker heartbeat; downloads reauthorize workspace and publication on every call |

## Service and Worker Writers

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/services/ingestion_pipeline.py` | Jobs, mappings, raw/normalized/curated rows | Accept one immutable workspace ID; never infer from names |
| `app/workers/ingestion.py` | Job claim/retry state and pipeline execution | Claim the source workspace snapshot and preserve it across retry |
| `app/services/sample_writes.py` | Sample/assay persistence | Require a run-derived workspace |
| `app/services/screening_imports.py` | Import batch, items and admission state | Take the workspace from the resolved request context; every target composite key repeats it |
| `app/services/screening_publish.py` | Screening runs, bindings, sources, acquisitions, samples, assay results and the result manifest | Take the workspace from the batch and revalidate live membership before the publishing transaction commits |
| `app/workers/screening.py` | Import claim, attempt and failure state | Claim the batch's workspace snapshot and never write science outside `screening_publish` |
| `app/services/correction_service.py` | Measurements and curation actions | Require workspace-scoped selections and reversal lineage |
| `app/services/curation/remap_handler.py` | Mapping updates and reprocessed measurements | Require the source workspace |
| `app/services/analysis_results.py` | Analysis run and results | Require workspace context and validate selected inputs |
| `app/services/derived_metrics.py` | Materialized derived metrics | Derive from run plus analysis lineage |
| `app/services/delegated_credentials.py` | Delegated credential creation, revocation and their audit rows | Require the active workspace, refuse a ceiling above the issuer's live role, and hide a run the workspace cannot see |
| `app/workers/export_control.py` | Export attempts, terminal request state, immutable output bytes and audit; global worker heartbeats | Preserve the request workspace through composite keys; restore live requester authority before manifest load and attachment; fence every attempt write by token and expiry |
| `app/services/audit.py` | Append-only audit rows | Write hash-v2 rows with nullable global/workspace scope |
| `app/db/seeds/runner.py` | Global metric catalog | Remains platform-admin/operator-only; it never receives a workspace |

## Scripts and Operator Commands

| Source | Decision |
| --- | --- |
| `app/db/corpus/loader.py` | Requires an explicit workspace for legacy direct use; the resumable corpus ledger bootstrap replaces it. Re-exported at `scripts/synth_data/load_corpus.py` |
| `app/db/load_demo_corpus.py` | Operator entrypoint for the corpus loader; resolves one explicit active workspace by slug or UUID and refuses any other status |
| `scripts/backfill_runs.py` | Requires an explicit operator workspace ID/slug and refuses omission |
| `scripts/backfill_temporal_boundaries.py` | Scopes its run selection to an explicit workspace |
| `scripts/convert_sample_time_to_datetime.py` | File-only converter; retained because it never reads or writes database state |
| `RunMetric` / `run_metrics` | No active writer; ownership inherits through immutable `run_id`, reads are workspace-scoped, and any future writer must derive the run from workspace context |
| `app/db/operator_database.py` | Read-only inventory/backup; no workspace mutation |
| `app/db/test_database.py` | Disposable test-database lifecycle; never points at a product database |
| Alembic migrations | Owner-role construction path; the pre-user baseline allows no quarantine inference, repair, backfill, or downgrade |

Generated company-history files are not database writers. The corpus bootstrap
command is the only supported full-corpus loader.

## Required Writer Rules

- Workspace ownership comes from resolved server context or an explicit local
  operator argument, never from a request-body owner, record name, CSV column,
  or synthetic-data heuristic.
- A writer may derive scope only through a database-enforced same-workspace
  parent relationship.
- Retryable work snapshots the workspace at job creation and does not
  re-resolve it under another principal.
- Mixed-workspace input IDs fail before any write and reveal no partial counts.
- Global catalog creation is never a side effect of ordinary workspace
  ingestion.
- Direct owners are non-null, and every row above carries dedicated positive
  and cross-workspace negative coverage. A new writer is added here only with
  the same coverage.

All constraints and duties here are installed by the frozen baseline
`pre_user_20260827_01`; see `docs/pre-v0-1-migration-policy.md`.

## Run rename and archive amendment (2026-08-17)

The `app/api/endpoints/runs.py` row above also covers two writers added in
GitHub issue #473: `PATCH /api/runs/{run_id}` (workspace scientist) renames a run,
edits its description, and sets any status except `archived` — which is also how an
archived run is restored — and `DELETE /api/runs/{run_id}` (workspace admin)
archives it by setting `status = 'archived'`.

Both satisfy the "Required Writer Rules" that stay in force. Ownership comes
only from the resolved request context: each writer loads the run through
`_get_scoped_run_or_404`, so a request body can never choose an owner and a run
in another workspace is a generic 404 taken before any write. Each mutation is
recorded through `app/services/audit.py` under `TargetType.RUN` with the owning
`workspace_id`, and the pair has positive plus cross-workspace negative coverage
in `backend/tests/test_workspace_write_scoping.py`.

Archiving is deliberately a soft delete recorded in the audit chain rather than a
hard delete or a curation-ledger action. `measurements.run_id` is
`ON DELETE RESTRICT`, so any run that carries measurements — every ingested run —
refuses the delete outright. A measurement-free run would delete, and would cascade
away its run events, phases, samples, assay results, data sources, derived metrics,
and `run_metrics` while nulling `analysis_runs.run_id` and `corpus_load_items.run_id`.
That last one is the provenance hazard: the delete releases the run's
`corpus_run_key`, so the corpus bootstrap silently re-creates the run as a new row and
the identity `uq_runs_workspace_corpus_run_key` exists to hold is lost. The curation ledger is the wrong
home for the same reason: `chk_curation_actions_action_type` constrains
`CurationAction.action_type` to seven measurement, mapping, and reversal actions,
none of them run-level, so a run entry would need a schema change and would add
nothing the hash-chained audit rows already provide.

## Identity writers amendment (2026-08-22)

The 2026-08 sign-in work added four sources that write identity rows, covering
five HTTP writers between them. They are recorded here rather than in the tables
above because the tables are a locked decision.

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/users.py` | User accounts, password hashes, platform role grants, workspace memberships | Platform-admin gate that does not wait for `WORKSPACE_ENFORCEMENT_ENABLED`; the workspace comes from an explicit `workspace_id` the admin names, never from context |
| `app/services/users.py` | The same rows; owns the SQL, not the transaction | Refuses a membership whose workspace does not exist, before any write |
| `app/api/endpoints/auth.py` | `users.password_hash`, on the sign-in that finds a superseded hash | Writes only the row the verified credential already identified |
| `app/db/bootstrap_admin.py` | One workspace, one admin account, one platform role grant, one active membership | Operator command; refuses to grant administrator access on a database that already holds accounts unless `--force-add`, and never rewrites an existing password |

The five HTTP writers are the platform-admin surface `POST /api/users`,
`PATCH /api/users/{user_id}` (which is also the administrative password set),
`POST /api/users/{user_id}/memberships`, and
`DELETE /api/users/{user_id}/memberships/{workspace_id}` — plus the
opportunistic password rehash on `POST /api/auth/login`.

How these sit with the "Required Writer Rules" that stay in force:

- **Ownership comes from resolved server context or an explicit operator
  argument.** A membership write is the second of those: a platform admin names
  the workspace, exactly as `scripts/backfill_runs.py` takes an explicit
  workspace and refuses omission. These writers create no product data, so there
  is no direct-owner column for a request body to choose.
- **Global catalog creation is never a side effect.** The role vocabulary is
  installed by the schema baseline (`alembic/baseline/structural_rows.sql`). None
  of these writers creates a role row; `bootstrap_admin` refuses and says the
  database was never migrated.
- **Revocation is deactivation.** `workspace_memberships.is_active` is what
  principal resolution filters on, so deactivating revokes access while keeping
  the grant history and the unique workspace/user slot. Deleting the row would
  discard both.

These writes are **not** recorded in the audit chain. `TargetType` has no `user`
or `workspace_membership` member and `audit_logs_target_type_check` constrains the
column, so auditing them needs a schema change. That is a gap to close, not a
decision that they should go unrecorded.

## Run data revision writer duties amendment (2026-08-29)

The run-data contract adds one duty for writers of persisted plot and comparison
inputs: the outer transaction owner increments `runs.data_revision` once per
distinct run whose scientific state actually changed, after the scientific
writes and audit attempts and immediately before the scientific commit. A strict
audit failure aborts the transaction. An audit drop allowed by the established
non-strict nested-savepoint policy does not suppress the increment when the
scientific state commits.
The increment uses the authoritative affected run IDs derived through the
existing workspace-scoped selection or parent lineage. A request body never
chooses an owner. Hidden or mixed-workspace run IDs fail with the existing
generic `404` before either scientific writes or revisions reveal partial
information.

### HTTP transaction owners

| Transaction owner | Revision duty |
| --- | --- |
| `app/workers/ingestion.py` — completed queued ingestion, assay, reprocess, and remap work | Increment the one source-derived run in the same transaction that publishes scientific rows, the completed job, and its terminal result. Upload/reprocess queue commits and failed processing do not increment; a duplicate terminal response returns the current unchanged revision. |
| `app/api/endpoints/curation.py` — quality mark-invalid, mark-suspect, and restore-quality requests | Increment each distinct run with at least one measurement whose persisted quality actually changed, once per action. Selection size and duplicate same-run rows do not add increments. |
| `app/api/endpoints/curation.py` — edit-value request | Increment the measurement's run once when the persisted value changes; an identical value does not increment. |
| `app/api/endpoints/curation.py` — curation-action reversal | Increment each distinct run with plot-visible state actually restored, once after the complete reversal. A reversal that changes only ledger state does not increment. |
| `app/api/endpoints/curation.py` — metric-remap requests and reversal of a remap | Increment the source/run once only after mapping, reprocessing, and correction all succeed. Failed ledger records may commit without an increment, and the internal reprocess does not increment again. |
| `app/api/endpoints/samples.py` — `POST /api/runs/{run_id}/samples` | After the manual sample write and audit attempt, increment the run once before commit. |
| `app/api/endpoints/samples.py` — `POST /api/samples/{sample_id}/assay-results` | After the assay-result and optional curated measurement writes plus the audit attempt, increment the sample-derived run once before commit. |
| `app/api/endpoints/runs.py` — event create | After the plotted event write and audit attempt, increment the run once before commit. |
| `app/api/endpoints/runs.py` — phase create and phase update | Increment the run once for a created phase or a phase update whose persisted plot-visible fields changed. An identical `PUT` does not increment. |

Services that use nested savepoints may return the distinct affected run IDs,
but they may neither commit nor hide an increment inside a failed branch. The
endpoint owning the outer scientific transaction is the only owner above.

### Operator transaction owners

| Transaction owner | Revision duty |
| --- | --- |
| `app/db/corpus/loader.py` — per-entry load transaction | For each newly loaded run/entry, increment once after pipeline ingestion, timestamp projection, events/phases, and samples/assays are staged and before the per-entry commit. Adopting or reconciling an already completed entry does not increment. |
| `app/db/backfill_corpus_timestamps.py` — per-run corpus timestamp repair or rebase | Increment each changed run once immediately before its commit. A dry run or run with no persisted temporal change does not increment. |
| `app/db/reprocess_uploads.py` — per-source empty-upload recovery | After successful reprocessing and any corpus restamp, increment the source-derived run once before commit. Dry, failed, or unchanged sources do not increment. |
| `scripts/backfill_runs.py` — per-run/file legacy assignment | The logical run/file assignment, all measurement batches, and one run increment share one atomic commit. Inner per-100-row commits are forbidden; failure of a later batch rolls back the assignment and increment together. |
| `scripts/backfill_temporal_boundaries.py` — aggregate backfill transaction | Collect the distinct runs whose persisted temporal boundaries changed and increment each once immediately before the existing aggregate commit. Dry-run rollback and unchanged runs do not increment. |

### Primitives and excluded transactions

`app/services/ingestion_pipeline.py`, `app/workers/ingestion.py`, sample and
assay write services, correction and remap services, shared temporal-boundary
and corpus-timestamp functions, and row/batch/bulk insertion primitives never
increment independently. They return or preserve enough run identity and
changed-state information for the owners above. No measurement, sample,
assay-result, pipeline-step, or retry loop owns a revision increment.

The following transactions do not increment because they do not commit a
contract-defined plot input: run rename, description, status, restore, or
archive; metric-mapping confirmation or edit without reprocessing; deviation
notes; audit or curation ledger writes alone; queue/job state; raw or normalized
staging alone; analysis or derived-output recomputation; global metric, unit,
role, identity, or settings changes; and test-fixture setup. Demo reset deletes
the run and therefore has no surviving counter to increment. Initial fixtures
and ordinary run creation rely on the database default of zero rather than
simulating a scientific mutation.

## Revision-increment exclusion correction (2026-08-30)

The "Primitives and excluded transactions" paragraph of the 2026-08-29
amendment lists `app/workers/ingestion.py` among the sources that "never
increment independently", and closes with "No measurement, sample,
assay-result, pipeline-step, or retry loop owns a revision increment". That
contradicts the "HTTP transaction owners" table in the same amendment, whose
first row names `app/workers/ingestion.py` as the owner of the ingestion
increment.

**The table row is correct and this correction supersedes the file-level
exclusion.** `backend/app/workers/ingestion.py` **is** a revision-increment
owner. `_publish_terminal_result` in that file calls `bump_run_data_revisions`;
the worker's processing path calls it after the pipeline's raw, normalized, and
curated writes and before the single `self._commit()` that follows, so the
increment commits atomically with the scientific rows, the completed job, and its
terminal result — exactly the duty the table assigns it.

The exclusion paragraph's remaining members are unchanged and stay in force.
`app/services/ingestion_pipeline.py` contains no call to
`bump_run_data_revisions`; nor do the sample and assay write services, the
correction and remap services, the shared temporal-boundary and
corpus-timestamp functions, or the row/batch/bulk insertion primitives. They
return or preserve run identity and changed-state information for the owners
above.

Read the "retry loop" sentence at the granularity the rest of the amendment
uses — the transaction, not the file. Within the worker, only the terminal
publication path owns an increment. The claim, lease-renewal, retry, backoff,
reap, and dead-letter transactions do not: they commit queue and lifecycle state
only, which the amendment already excludes as a contract-defined plot input. A
retry that reconciles work already completed returns the current unchanged
revision.

## Identity audit correction (2026-09-02)

This supersedes the 2026-08-22 amendment's statement that the identity writes
"are **not** recorded in the audit chain". They are recorded. `TargetType.USER`
exists, `audit_logs_target_type_check` admits `user`, and
`app/services/identity_audit.py` writes the rows: account creation and update,
invite issue and acceptance, password reset, membership change, and
access-request decisions, all under target type `user`.
`app/api/endpoints/users.py` and `app/api/endpoints/auth.py` call it.

Two writers in that amendment's table still write no audit row: the opportunistic
password rehash on `POST /api/auth/login` (`_rehash_password_if_needed`) and the
operator command `app/db/bootstrap_admin.py`. Every duty in the amendment is
otherwise unchanged.

## Stable sample import associations (2026-09-05)

`app/services/ingestion_pipeline.py` writes `sample_imports` inside the worker's
scientific transaction. Ownership is inherited through the stable sample's run;
a database constraint trigger requires the source to share that run and the job
to share that source. Generation reset and replacement remove only associations
and results belonging to the selected generation/source. They never delete a
physical sample. The worker remains the sole revision owner for this mutation.


## Canonical catalog rollout writer (2026-09-05)

`app/db/adopt_canonical_units.py` is an operator-only, global catalog transaction.
Its reviewed plan explicitly requires `workspace_scope: "all"`, because the catalog
is global and adopting a unit must repair historical assays in every workspace at
once. It accepts no run, sample, source, or workspace IDs from a request. It derives
each assay's workspace through its database-enforced run relationship, preserves all
owner and lineage fields, recovers a missing reported-unit ID only from the known
legacy corpus writer's explicit stored header, bumps each changed run once, and writes that run's audit
under the same workspace. Catalog history and catalog audit remain global. Dry-run
changes nothing, and a failure rolls back the catalog, assays, revisions and audits.
Cross-workspace positive and failure coverage is in `test_canonical_unit_rollout.py`.

## Planned experiment authoring (2026-09-05)

`app/api/endpoints/experiments.py` owns `POST /api/experiments` and
`PATCH /api/experiments/{experiment_id}`. `app/services/experiments.py` stages
workspace-derived experiments and immutable `experiment_changes`; the shared
`app/services/command_receipts.py` owns the transaction and retained reference-only
receipt. Scientist authority, workspace and body-reference visibility are checked
before publication and on receipt replay. Identity, session and membership locks
protect live authority; experiment locks protect revisions. Changed domain rows,
change evidence, strict audit and receipt commit together. No-op edits retain only
a receipt. These metadata fields change only record_revision; new experiments start
both counters at one. No Run.data_revision changes here.

The planning tables enforce same-experiment, same-workspace lineage through composite
foreign keys. Migration backfill preserves one unclassified design unit and an
unknown-time binding per existing home run.

### Design authoring writers (2026-09-05)

`app/api/endpoints/experiment_design.py` owns the scientist-only factor, design-unit,
and condition PUT batches. `app/services/experiment_design.py` derives ownership
from the resolved workspace, scopes every supplied child identity before permission
checks and replay, locks the parent experiment and checks its revision before editing.
Each command atomically publishes its receipt, change, audit, record revision and
context revision. Factor versions remain immutable; condition replacements retain
the previous assignment and definition pin. Planned units require explicit sample roles.
No design writer updates execution identity or run data revisions.

## Acquisition writer amendment (2026-09-05)

The timeseries pipeline records one acquisition per parser channel through
`services.acquisitions.ensure_source_segment`, then propagates the mapping through
normalization, validation, curation, and replacement generations. The assay pipeline
uses the same service for its source's long-assay channel; `sample_writes` requires
that mapping for imports and creates one source-free acquisition for each manual
assay entry. The corpus loader reuses its parsed channel mapping and records the
actual source-cell origin on synthetic assay observations. No writer infers a
shared stream from run, sample, metric, or timestamp equality. Explicit segment
association requires an existing acquisition in the same run/workspace/source
kind and the caller's matching native-origin declaration.

## Execution membership writers (2026-09-05)

`app/api/endpoints/experiment_membership.py` owns scientist-only existing execution
binding and reasoned unassignment commands. `app/services/experiment_membership.py`
scopes all run and unit IDs before permission checks and receipt replay, locks the
experiment then runs and units, and publishes Run home, current unit pointer, retained
binding interval, parent revisions, authored change, strict audit and receipt together.
New inline units explicitly declare sample role; existing unclassified roles stay
unchanged. Binding an execution activates a planned study. Unassign preserves unit
roles, conditions, placement and scientific execution data; it never changes
Run.data_revision. Correspondence between current pointers and open intervals is
enforced by deferred database triggers in addition to existing run/home guards.

## Lifecycle and reference writers (2026-09-05)

`app/api/endpoints/experiment_lifecycle.py` derives the study from the selected workspace
and delegates archive, restore and legacy classification to current admin authority;
start, complete and reopen require scientist authority. The service locks the experiment,
checks its revision, and publishes lifecycle state, change, audit, receipt and completion
snapshot together. Lifecycle changes leave context_revision and Run.data_revision unchanged.
Completion freezes bounded authored context, Run revisions and native unit definitions
with the final shared catalogue epoch fence. Unavailable responses require acknowledgment
and reason. Historical classification never fabricates a completion milestone.

`app/api/endpoints/experiment_references.py` and `app/services/experiment_references.py`
check both visible parents before permission and replay, lock experiment then Run, and
retain labeled reference intervals. Add/remove changes both experiment revisions without
changing Run home or data_revision. Database guards reject active home/reference overlap
from either writer side and retain immutable added evidence after removal.

`app/services/command_receipts.py` retains per-experiment result associations for single
and multi-parent commands. Original multi-parent identities remain on the immutable receipt
after parent deletion so receipt access cannot become a partial replay. The confirmed
workspace reset removes remaining group receipts after deleting workspace experiments.

### Historical scientific unit review (2026-09-05)

`services.scientific_readiness.apply_readiness_batch` is an operator-only writer.
Its explicit workspace and run revision pin every selected measurement or run-owned
assay. Source rows are locked in UUID order before the run; pending/running source
jobs block apply. The service re-inventories the exact evidence and reviewed catalogue,
then writes owned review metadata without changing values, quality or mappings. It
advances the run data revision once and stages strict audit in the caller's bounded
transaction, with the catalogue epoch fenced last. Optional repairs use the existing
workspace-scoped enqueue/reprocess writer. Orphan inventories are not writable.

### Atomic execution moves (2026-09-05)

`app/api/endpoints/experiment_moves.py` and `app/services/experiment_moves.py` own
reasoned scientist moves across an exact set of revision-checked workspace parents.
They lock experiments, runs, and design units in UUID order; retain source slots and
closed binding intervals; and remove a destination reference only on explicit
acknowledgement. Each changed parent receives one authored/context revision and
change/audit row tied to the grouped receipt. Execution scientific rows and data
revisions remain unchanged. Replays require the complete original visible parent set.

### Selected planned follow-ups (2026-09-05)

`app/api/endpoints/experiment_duplicate.py` and `app/services/experiment_duplicate.py`
create a new planned predecessor-linked experiment at a checked source revision.
Selected active design units, active factors and exact planned-assignment versions
receive new identities; no recorded conditions, executions, bindings or conclusions
are copied. Unknown study classification and unclassified source sample roles require
explicit authoring inputs. Reference intervals copy only by explicit choice, with fresh
identities. Source visibility and selected/override unit ownership are rechecked before
replay. All result rows, initial history, audit and receipt publish atomically.

`app/api/endpoints/experiment_export.py` is read-only and uses the shared scientific
snapshot session for current selections; completion exports select only from the
retained context. Both JSON and formula-safe CSV disclose complete cohort counts and
exact selection/page metadata. Native unit definitions and planned/recorded value
versions stay tied to the exported context.

## Retained scientific inputs amendment (2026-09-05)

The private retained-input service adds workspace-owned storage allowances,
reservations, blob ledger rows, input manifests, ordered chunk references and original
source pins. Every new owner column is non-null and included in startup readiness.
Composite foreign keys enforce the manifest/run/acquisition/source/upload/blob owner
chain. The volume capacity control remains global because all workspace writers share
one physical retained volume. New scalar execution history remains in AnalysisRun and
AnalysisResult; its manifest fixes the run/workspace identity and is immutable. Private
storage keys do not grant read authority.

### Upload into an existing planned unit (2026-09-05)

`app/api/endpoints/upload.py` accepts an optional closed destination containing an
experiment and existing unit. This technician command requires current planning
capability, an idempotency key, and the parent's exact authored revision. It creates
only a new unhomed execution, retained source, queue job, private immutable destination
intent, strict upload audit and reference-only receipt. Queueing never binds the unit
or advances experiment revisions. The intent derives workspace and credential identity
from verified server context; it retains no bearer token or API-key verifier.

`app/services/upload_destination.py` rechecks initiating identity, original credential,
active membership and capability at execution. The worker locks authority, experiment,
source and uploaded file, new Run and unit before its job and science locks. An editable parent, unchanged
revision, active empty unit, unhomed Run and available home capacity are required.
Binding, activation, both parent revisions, interval/change/audit evidence, scientific
rows, terminal result and one Run data revision commit together only after nonempty
successful ingestion and the final lease/capability/credential fence. Failed attempts
retain the queue receipt and source but publish no partial binding or science. Existing
uploads without a destination and replacement ingestion of a bound Run keep their
existing behavior.

## Scientific response jobs amendment (2026-09-05)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/experiment_responses.py` with `app/services/experiment_responses.py` | Response definitions, immutable spec versions, experiment revisions, change/audit/receipt | Parent experiment scoped before role and replay; same-experiment composite FKs; scientist floor |
| `app/api/endpoints/experiment_responses.py` with `app/services/response_jobs.py` | Batches, jobs, workspace control row, strict `response_job` audit | Selected runs and versions scoped before permission; workspace from the resolved context; the initiating credential identity comes from the shared authority helper |
| `app/services/response_jobs.py` (`cancel_job`) | Job cancellation state, attempt cancel marker, strict audit | Job scoped by workspace; runs with the responses capability disabled |
| `app/workers/response_control.py`, `response_supervisor.py`, `response_watchdog.py`, `response_child.py` | Attempts, job state transitions, current result pointers, strict `response_job` audit | Every write is token-fenced; workspace inherits from the claimed job; the child restores and rechecks the initiating authority before science and again before commit |
| `app/services/pilot_catalogue_plans.py` via `app/db/pilot_catalogue.py` | Global plan registrations, the active-plan control row, strict global audit | Operator-only host command; no workspace and no HTTP writer |

Required writer rules stay in force. `scientific_workspace_control` and
`scientific_preparation_admissions` are control rows created lazily under the workspace
control lock; they hold no scientific evidence. The guarded workspace reset already deletes
experiments first, which cascades batches, jobs, attempts, definitions, versions and pointers;
retained execution evidence referenced by a pointer is refused earlier by the retained
evidence inspection, so reset cannot orphan a published result.

## Prepared matrix read amendment (2026-09-05)

`GET /api/experiments/{experiment_id}/matrix` and `services.prepared_study` are
read-only consumers, with no new writer. The independent scientific snapshot scopes
Experiment, home Runs, explicit labeled references, response definitions/current
pointers, compact retained evidence and jobs to the selected workspace. Hidden or mixed
selection is a generic 404. No observation read, retained-file access, evaluator,
implicit job or audit write occurs on this path.

## Response-input discovery read amendment (2026-09-05)

`endpoints.response_input_discovery` and `services.response_input_discovery` add no
writer. Study/run/acquisition metadata is selected through the resolved workspace,
current home or explicitly selected current labeled reference, and per-run event/
phase ancestry. The selected metric UUID resolver reads global catalogue metadata.
Every new route is classified in the route and read-scope inventories. These reads
never calculate run durations, query observations, load metadata blobs, enqueue work,
write receipts/audits, or activate the responses capability.



### Prepared descriptive summary (2026-09-05)

`GET /experiments/{experiment_id}/summary` has no writer. It resolves an explicitly
workspace-scoped study/factor/cohort in one read-only scientific snapshot and derives
bounded descriptive summaries from retained scalar projections. It creates no jobs,
receipts, scalar results or retained files.

## Completion scalar lineage amendment (2026-09-05)

`services.completion_responses` extends the existing scientist complete transition with
same-workspace immutable `ExperimentCompletionScalarPin` children. The locked parent
Experiment owns every response/specification; the execution/run/workspace, result and
manifest relationships are database-enforced. Pins are accepted only in the server-owned
snapshot publication transaction and must exactly match every retained scalar cell in
the frozen response manifest. No mutable current-pointer identity is pinned. Snapshot,
pins, lifecycle change, audit and command receipt share the existing atomic transaction.
The snapshot detail reader filters both snapshot and pin rows by workspace and experiment;
its `pin_limit` (50, maximum 200) and `pin_offset` page only relational evidence discovery.

### Prepared study export (2026-09-05)

The existing study export's matrix representation is a viewer read in one scientific
snapshot. It consumes prepared current data or the explicitly scoped completion's
frozen response manifest. It adds no writer, job, evaluator or observation read.

## Contained response preview amendment (2026-09-05)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/response_preview.py` with `app/services/response_preview.py` | One `scientific_preparation_admissions` row, the workspace control row and one `scientific_preview_attempts` row | Study, requested run and every explicitly bound acquisition, phase and event are resolved in the workspace before the scientist role check; the workspace comes from the resolved context and the initiating credential identity from the shared authority helper |
| `app/workers/preview_control.py`, `preview_supervisor.py`, `preview_child.py` | Claim, child identity, backend triple, terminal reason and the bounded ephemeral payload on that one row | Every write is token-fenced; the workspace inherits from the claimed preview; the child restores and rechecks the initiating authority, capability and plan before reading science |

`scientific_preview_attempts` holds no scientific evidence beyond one bounded ephemeral
payload the route releases once and then clears. The preview path writes no response
definition, spec version, `AnalysisRun`, `AnalysisResult`, manifest, chunk, blob, storage
reservation, job, batch, current pointer, receipt or audit row. It reads observations
through the same streaming evaluator core the durable path uses, with no chunk writer
attached, so nothing is retained on disk.

Occupancy needs something physical to prove. `admit_preparation` counts an admission as
active while its preview is claimed, recorded a child or a backend, and has not been
released, and that holds past the logical expiry. `expire_preparations` deletes an
admission only when no such preview remains, so cleanup can never erase an unconfirmed
process identity, and a request no consumer ever claimed is deleted with its admission
rather than pinning a slot for good.

`ResponseWatchdog` recovers previews as well as durable attempts: on the claiming host
and PID namespace it terminates the child through its verified pidfd, cancels then
terminates the registered backend by exact identity, and releases the slot only once exit
and absence are both proven. It leaves a preview whose own supervisor is still alive.

`trg_scientific_preview_attempts_guard` enforces in the database what the service treats
as assign-once: admission, workspace, principal and credential identity, token, request
and its digests, plan, deadline and creation time never change; claim, child and
cancellation identities are write-once; a finished preview cannot gain a payload or a new
backend; and a released preview may only have its ephemeral payload cleared.

`POST /api/experiments/{experiment_id}/responses/preview` is classified in both the route
permission and the read-scope inventories. It is a `POST` because the selection is a
body, not because it writes: it is a workspace read guarded by its parent study, its
hidden behaviour is the same generic 404 as the surrounding study reads, and its scientist
floor is recorded as such rather than relaxed to viewer.

### Typed scientific queries (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/scientific_queries.py` | One ephemeral `scientific_preparation_admissions` row and the workspace control row it locks, through the shared `admit_preparation`; nothing else | The workspace comes from the resolved request context, and the admission is taken and released on a control session separate from the read-only scientific snapshot |
| `app/services/scientific_queries.py`, `app/services/series_queries.py`, `app/services/assay_reads.py` | Nothing | Series reads resolve every requested run through the workspace-scoped run query; response and table reads go through the existing prepared study reader; both refuse a hidden or mixed selection as a generic 404 before any count |

`POST /api/scientific-queries` takes its slot in a short control transaction that commits
before the scientific snapshot opens, and releases it in a second short transaction
whether the query succeeded, refused or raised. That row is interactive control state, not
domain evidence: it carries no scientific value, expires on its own, and both operations
remain classified as workspace reads in the route and read-scope inventories.
`POST /api/scientific-queries/estimate` writes nothing at all.

Neither route evaluates a method, scans observations for prepared results, or creates a
job, receipt, audit row, retained file, response definition, spec version, execution,
result, manifest or current pointer. Metric UUIDs resolve against the global catalogue.
`services.assay_reads` moves the existing sample and assay projections out of the samples
endpoint without changing what they read.

### Immutable artifacts (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/artifacts.py` | One ephemeral `scientific_preparation_admissions` row and the workspace control row it locks, through the shared `admit_preparation`; nothing else directly | The workspace comes from the resolved request context; the admission is taken and released on short control transactions of its own, separate from the request session, the read-only preparation snapshot and the command transaction, and the route gives the slot back the moment its snapshot closes rather than after the command commits |
| `app/services/artifacts.py` | `artifacts`, `artifact_versions`, `artifact_input_manifests`, `artifact_dependencies`, `artifact_materializations`, plus the command receipt and audit rows `execute_command` owns | Every row carries the command's resolved `workspace_id`; the artifact is resolved through the workspace-scoped query first, and every parent chain is a composite key that includes the workspace |
| `app/services/artifact_requests.py` | `artifact_materialization_requests`, and the `artifacts`/`artifact_versions` rows an asynchronous create or version needs | Same resolved workspace; the request's target version is reached through the same composite key, and cancellation locks the request row inside the command transaction |
| `app/services/artifact_kinds.py`, `app/core/digests.py` | Nothing | Preparation reads through the same bounded series and prepared-study services the typed queries use, which resolve visibility before any count |

`GET /api/artifact-kinds` returns only code-owned JSON Schemas. It carries no workspace
row, is identical for every caller, and is classified `global`/`authenticated_global`
rather than workspace-scoped. `POST /api/artifacts/preview` is a `POST` because the
selection is a body, not because it writes: it is a workspace read guarded like the typed
queries, and it creates no artifact, version, materialization or domain row.

The artifact dependency edges pin `runs`, `acquisitions`, `data_sources`, `experiments`,
`analysis_runs`, `analysis_results` and `scientific_input_manifests` with
`ON DELETE RESTRICT`. They introduce **no storage key of their own**: retention runs edge
→ `data_sources`/`uploaded_files` row → path, so `retained_storage`'s
`assert_retained_paths_unpinned` and the `retained_cleanup_referenced` check still cover
every retained storage key, and the operator backup enumeration is unchanged. A later kind
that pins a blob or storage key directly must extend those guards, this inventory and the
backup enumeration in the same revision.

Nothing in this lane writes a measurement, response definition, spec version,
`AnalysisRun`, `AnalysisResult`, retained manifest, chunk, blob, storage reservation,
response job or current response pointer. A refresh never bumps `Run.data_revision`.

#### Asynchronous materialization runtime (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/workers/artifact_control.py` | `artifact_materialization_requests` state, counters and outcome, `artifact_materialization_attempts`, and on publication the manifest, edges, materialization, artifact heads and audit row | Every write names the attempt token, so a superseded owner matches zero rows; publication reconstructs the initiating credential from the request and then actually authorizes it against live workspace membership before a row is inserted |
| `app/workers/artifact_child.py` | Nothing directly; it prepares in a read-only scientific snapshot and calls the control publication | The reconstructed identity is authorized before preparation and again inside the publication transaction |
| `app/workers/artifact_supervisor.py` | Claim, child identity, heartbeat and the terminal attempt row | A third typed consumer on the response runtime, with its own claim fences, heartbeat and 1 GiB address-space cap |

The request's foreign key to its command receipt is deferred, because the receipt is
written by the command machinery after the handler that inserts the request returns, in
the same transaction. Success can only name a materialization of exactly
`target_version_id`, and the publication refuses when the head the request observed is no
longer the current head, so an old completion installs nothing. Failed, cancelled and
stale attempts publish no payload.

A claim also writes one `scientific_preparation_admissions` row through the shared
`admit_preparation`, charged to the request's own principal, and the attempt names it.
That is the same pool the typed queries, the response preview and the artifact preview
draw on, so materialization cannot add capacity beside them. `finalize_attempt` finishes
that admission only when it releases the attempt, and `expire_preparations` never removes
an admission a materialization attempt references.

`ResponseWatchdog` now recovers artifact attempts as well as scalar attempts and previews:
same host and PID namespace, same pidfd-verified child termination, same cancel-then-
terminate of the registered scientific backend by exact identity, and the slot released
only once exit and absence are both proven. `app/services/retained_storage_operations.py`
reports `artifact_payload_count` and `artifact_payload_bytes` per volume and per workspace
in its measurement; it charges nothing, and the deferred accounting decision is recorded
in `docs/contracts/artifacts.md`.

### Editable boards (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/boards.py` | Nothing directly | The workspace comes from the resolved request context; every board is resolved through the workspace-scoped query before a command runs |
| `app/services/boards.py` | `boards`, `board_items`, `board_citations`, plus the command receipt and audit rows `execute_command` owns | Every row carries the command's resolved `workspace_id`; each artifact, materialization and cited item is resolved through a workspace-scoped query first, and every parent chain is a composite key that includes the workspace |

Board writes touch no artifact, version, materialization, manifest, dependency edge or
scientific row. Removing a board item deletes one `board_items` row; the artifact it
showed and every dependency that artifact pins are `ON DELETE RESTRICT` and survive
untouched. A board read evaluates no observation table.

### Code-owned starter templates (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/artifact_templates.py` | One ephemeral `scientific_preparation_admissions` row and the workspace control row it locks, through the shared `admit_preparation`; nothing else directly | The workspace comes from the resolved request context; the admission is taken and released on a control session separate from both the read-only preparation snapshot and the command transaction |
| `app/services/artifact_templates.py` | Through `services.artifacts` and `services.boards` only: the artifacts, versions, manifests, edges, materializations, board, items and citations of one instantiation | Every row carries the command's resolved `workspace_id`; preparation reads through the same bounded services the typed queries use, and the board document is re-resolved against workspace-scoped queries before a single row is written |

`GET /api/templates` and `GET /api/templates/{key}` return only code-owned definitions.
They carry no workspace row, are identical for every caller, and are classified
`global`/`authenticated_global`. `POST /api/templates/{key}/preview` is a `POST` because
the bindings are a body, not because it writes: it is a workspace read guarded like the
typed queries, and it creates no artifact, board, version, materialization or domain row.

One instantiation is one command transaction. A failure anywhere in it — a binding that
resolves to nothing, a changed input vector, a refused citation set or an unstaged audit
row — leaves no artifact, no board and no partial item set.
### Report publication (2026-09-06)

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/report_publications.py` | Nothing directly; it resolves the board, refuses a non-human publisher and runs the command | The workspace comes from the resolved request context and is the only scope the command handler receives |
| `app/services/report_publication.py` | `report_publications`, `report_publication_items`, `report_publication_citations`, plus the command receipt and audit rows `execute_command` owns | Every row carries the command's resolved `workspace_id`; the board is resolved and share-locked in that workspace; every pinned artifact and materialization is resolved through a workspace-scoped query first, and every pin is a composite key that includes the workspace and the materialization's own version and artifact |

A publication writes no artifact, version, materialization, dependency edge, run,
study, response, execution, retained manifest or storage row, and it never bumps a
`Run.data_revision`, an `Experiment.context_revision` or the catalogue epoch; it takes
share locks on those rows and refuses when they moved. Its pins reference the artifact
graph `ON DELETE RESTRICT`, so an edition keeps every materialization, version, input
manifest and, through the artifact dependency edges, every run, acquisition, source and
execution it froze. It introduces no storage key of its own: the retention chain is
still edge → `data_sources`/`uploaded_files` row → path, and `retained_storage`'s
guards are unchanged. Only a human session or the registered development identity can
publish; the `report_publications` check constraint refuses a service principal's API
key even if an application path ever reached the insert.


## Response dependency refresh (2026-09-12)

`POST /api/experiments/{experiment_id}/responses/refresh` uses the existing response-job
writer and command receipt transaction. It resolves every selected run/specification in
one workspace before authority detail, locks the workspace control and editable study,
and admits only needed pairs. Its immutable batches distinguish sparse refresh from
explicit recompute. New jobs pin run/catalogue generations and both implementation
digests; admission ordering is allocated under the control lock. Matching work retains
its original initiating credential and expiry, and terminal failures require explicit
resubmission. Publication keeps immutable executions and advances only an editable
study's current pointer without replacing a newer successful admission. No refresh
changes a run revision, completion scalar pin or publication pin.


`GET /api/experiments/{experiment_id}/responses/{response_id}/history` and `/diff`
write nothing. The reader resolves the exact study/response/run and both selected
execution identities in one workspace before payload sizing or disclosure. It reads
only bounded retained context, outcomes and chunk/source ledger identities, never
observation chunks or source files. Its consumed canonical/output unit chains, complete
window proof and input-evidence content identity are frozen evidence; runtime identity
is separate. Unknown or mixed selected lineage is a generic 404.

## Unconditional workspace boundary (2026-10-12)

Workspace enforcement is no longer a deployment setting, so every writer in this inventory
runs inside the workspace boundary. The `app/api/endpoints/users.py` row of the identity
writers amendment keeps its platform-admin gate; there is no longer a flag for it to wait on.

## Global unit and setting audit (2026-10-13)

`PUT /api/units/{unit_id}` (`app/api/endpoints/units.py`) and `PUT /api/settings/{key}`
(`app/api/endpoints/settings.py`) write one global audit row in the transaction that
commits the change, with no `workspace_id`. A unit edit is recorded under target type
`unit` with the unit's symbol, base unit and exact factor and offset before and after;
a setting edit under `system_setting` with its value before and after. A request the
handler rejects writes neither the change nor an audit row.

## Documentation endpoints write nothing (2026-10-13)

`app/api/endpoints/docs.py` serves only the platform-admin schema reads and writes nothing,
so its row in the HTTP writers table no longer applies.

## Platform commands (2026-10-22)

Global writes to settings, units, metrics, users and access requests stay outside the
workspace spine: no workspace owns their rows and `command_receipts.workspace_id` stays
non-null. They run under the platform command rule, `execute_platform_command`
(`app/services/platform_commands.py`), reached from a route through
`run_platform_command` (`app/api/command_routes.py`), which applies the route's error
policy after the rollback. In one transaction the executor:

- runs the command budget (`COMMAND_STATEMENT_TIMEOUT_MS`, default 15 s, and
  `COMMAND_LOCK_TIMEOUT_MS`, default 5 s) and passes its deadline to the handler;
- takes the serializer the writer passes, if any, before any authority row is locked.
  The serializer must take a transaction-scoped lock such as `pg_advisory_xact_lock`; a
  session-level advisory lock outlives the commit and blocks every later command;
- re-checks live platform-admin authority (`assert_live_platform_admin`). For a human
  it share-locks the `users` row, then the `user_sessions` row, then the `admin` grant in
  `user_roles`. For an API-key service principal, which has no session row, it
  share-locks the `service_principals` row and checks its key hash, then the `admin`
  grant in `service_principal_roles`. It never locks the `roles` row;
- runs the handler, which stages the change and its strict audit row, then flushes,
  checks that the credential is still current and commits once.

It writes no receipt. A lost grant answers `403 platform_admin_required`; a revoked,
expired, deactivated or delegated credential answers `401 credential_revoked`; a
platform refusal is never a `404`. A lock or statement timeout, a deadlock or an
exhausted budget rolls back and answers `409 command_busy` with `Retry-After: 1`.
Writers that pass the same serializer run one after the other, so the second re-checks
authority after the first commits. A writer listed here keeps its admission-time
`require_platform_admin` gate and bare commit until it moves onto the executor.

## Run commands on the workspace spine (2026-10-24)

The five run writers in `app/api/endpoints/runs.py` (`PATCH /api/runs/{run_id}`,
`DELETE /api/runs/{run_id}`, `POST /api/runs/{run_id}/events`,
`POST /api/runs/{run_id}/phases`, `PUT /api/runs/{run_id}/phases/{phase_id}`) run
through `run_scoped_command` with their handlers in `app/services/run_commands.py`,
under the operations `run.update`, `run.archive`, `run.event.create`,
`run.phase.create` and `run.phase.update`. The handlers stage the audit row and bump
the run's data revision; the runner takes the advisory lock, re-checks live workspace
authority, checks that the run is visible inside the lock (`visible_run`, a generic
`404` otherwise), records the receipt and commits. No handler commits.

Every one of the five requires `Idempotency-Key`. A replay answers the committed
receipt with `Command-Replayed: true`; the same key with a different request is
`409 idempotency_key_mismatch`. The response body of all five is a
`RunCommandReceiptRead`: the receipt plus a result naming the `run`, `run_event` or
`process_phase` it created or changed and the run's `data_revision` after the command.
`DELETE /api/runs/{run_id}` therefore answers `200` with the receipt, not `204`. A
rename that changes nothing and an archive of an archived run answer a receipt without
an audit row. The run operations carry no capability gate; they are named in
`UNGATED_OPERATIONS` (`app/services/command_receipts.py`), which is the only way a
scoped command runs without one.

The run lifecycle is four statuses, `draft`, `running`, `completed` and `archived`, and
the database enforces it (`chk_runs_status`). Archiving stays a status change, as the
2026-08-17 amendment decided.

## Sample commands on the workspace spine (2026-10-24)

The two sample writers in `app/api/endpoints/samples.py` (`POST /api/runs/{run_id}/samples`,
`POST /api/samples/{sample_id}/assay-results`) run through `run_scoped_command` with
their handlers in `app/services/sample_commands.py`, under the operations
`sample.create` and `assay_result.create`, both named in `UNGATED_OPERATIONS`. The
routes and the five run writers share one wrapper, `run_command` in
`app/api/command_routes.py`, which parses the path id, runs the visibility check inside
the lock (`visible_run`, or `visible_sample` joined through the sample's run, a generic
`404` otherwise) and shapes the receipt.

Each handler locks the run `FOR UPDATE` first, then stages its rows and a strict audit
row: a dropped audit row aborts the command instead of being logged, which replaces the
"audit attempt" the 2026-08-11 table above describes for these two rows. The assay
handler writes no curated measurement; the curated projection is the scientific worker's.
It reads the catalogue epoch before resolving the unit and again after the write, and a
changed epoch raises `CatalogueEpochChanged`, which the shared refusal handler answers
as `409 scientific_catalogue_changed` with `Retry-After: 1` and no `message`, the same
answer the ingestion job records. A duplicate sample code is checked under the run lock
and answers `409 sample_code_exists` with the `sample_code`; the unique constraint
`uq_samples_run_code` stays the enforcement. An unknown metric code or unit and an
incompatible unit dimension keep their `422` answers.

Both require `Idempotency-Key` and answer a `RunCommandReceiptRead` whose result names
the `sample` or `assay_result` created and the run's `data_revision` after the command;
the sample and assay-result bodies are read back through the `GET` routes. The
`SampleMutationResponse` and `AssayResultMutationResponse` wire shapes are gone. The
assay entry form sends both commands through `useSampleCommand`, keeps the id of a
sample it created so a refused assay retries without recreating it, and invalidates the
run, its samples, its assay results and the assay count on each receipt.

## Metric mapping and unitless review writers (2026-10-25)

This corrects the `app/api/endpoints/metric_mappings.py` row of the HTTP writer table.
That module writes the mapping edit (`PATCH /api/metric-mappings/{mapping_id}`) and
mapping confirmation (`POST /api/metric-mappings/{mapping_id}/confirm`); it neither
remaps nor reprocesses. Both derive the workspace from the mapping's source and require
technician membership. The workspace-admin unitless confirmation
(`POST /api/runs/{run_id}/dimensionless-review/{metric_id}`) lives in
`app/api/endpoints/dimensionless_review.py` and writes unit-review metadata, the run's
`data_revision` and its audit row through `app/services/dimensionless_review.py`.
The mapping read models are in `app/api/metric_mapping_views.py`.

Their refusals carry codes, with the former text kept as `message`. The mapping writes
answer `422 metric_not_found`, `422 unit_not_found` (an unknown unit id or symbol) and
`422 mapping_unresolved` (confirming a mapping without a metric). The unitless preview
and confirmation answer `409` with `scientific_catalogue_required`,
`metric_not_unitless`, `unitless_review_empty`, `unitless_evidence_unsupported` or
`unitless_review_changed`, and `409 unitless_review_refused` for a readiness refusal
raised while the batch is applied. An exhausted readiness deadline answers
`409 command_busy` with `Retry-After: 1`.

## Metric mapping commands on the workspace spine (2026-10-25)

The mapping edit (`PATCH /api/metric-mappings/{mapping_id}`) and mapping confirmation
(`POST /api/metric-mappings/{mapping_id}/confirm`) run through `run_scoped_command` with
their handlers in `app/services/metric_mapping_commands.py`, under the operations
`metric_mapping.update` and `metric_mapping.confirm`, both named in
`UNGATED_OPERATIONS`. The runner re-checks technician membership inside its lock and
checks that the mapping's source is in the workspace (a generic `404` otherwise). Each
handler locks only the mapping row (`FOR UPDATE OF metric_mappings`), stages a strict
audit row in the command's workspace, and never commits. A lock or statement timeout
answers `409 command_busy` with `Retry-After: 1`.

Both routes take an optional `Idempotency-Key`. With one, a repeat of the same request
replays the committed receipt with `Command-Replayed: true` and the same key with a
different request is `409 idempotency_key_mismatch`. Without one, each request gets its
own key, so confirmation stays repeatable after a curation reverse unconfirms the
mapping. The response stays the mapping (`MetricMappingRead`), read after the commit,
with the receipt named in `Command-Receipt-ID`. An edit that changes nothing and a
confirmation of a confirmed mapping commit a receipt and no audit row.

## Mapping and curation writes require the key (2026-10-27)

This changes the optional key of the 2026-10-25 mapping section. The mapping edit and
confirmation and every curation write require `Idempotency-Key`; a request without one
is `422 idempotency_key_required` and one outside the accepted pattern is
`422 idempotency_key_invalid`, both before anything is written. A repeated confirmation
after a curation reverse unconfirms the mapping is a new command with a new key.

The five curation writes on the scoped runner (`curation.mark_invalid`,
`curation.mark_suspect`, `curation.restore_quality`, `curation.deviation_note`,
`curation.edit_value`) scope their receipt by the client's key, and the edit-value
receipt includes the measurement id. A repeat of the same request answers
`Command-Replayed: true` with the same `Command-Receipt-ID` and no second correction:
the body is the committed action as it now stands, with each changed run's current
`data_revision`. The same key with a different request is
`409 idempotency_key_mismatch`.

The two remap routes and the reverse route keep their audit-log replay; they take the
same key pattern, and the same key with a different request stays a `409` curation
conflict. The run detail page sends every mapping and curation write through
`useReceiptCommand`, which keeps the key of an unconfirmed attempt for its retry.

## Preview control transactions (2026-10-27)

`POST /api/experiments/{experiment_id}/responses/preview` stays outside
`run_scoped_command`. Its admission must commit before the contained consumer, on another
connection, can claim it; the request then waits up to ten seconds with no transaction
open; delivery and cancellation are separate token-fenced transactions; and a preview
writes no receipt. One command transaction around all of it would leave every preview
unclaimable and hold the workspace control row and the authority locks through the wait.

Instead the route runs **preparation control transactions**, in
`app/api/endpoints/response_preview.py`, under these rules:

1. **Live authority inside the transaction.** Admit and release each re-check live
   workspace authority inside themselves. Release also locks the active plan
   (`active_plan(db, lock=True)`), so a plan activation cannot commit between its
   comparison and the release, and runs the final credential-expiry check
   (`assert_command_credential_current`) after the strict decode, immediately before its
   commit. Cancel only narrows what happens and is not gated.
2. **One commit.** Admit, release and cancel each commit exactly once. The visibility
   check and each poll are read-only and end in a rollback.
3. **Bounded waits.** Each transaction runs under `transaction_budget`. Admit waits at
   most 2,000 ms for a lock under a 5,000 ms total; release, cancel, the nested
   visibility check and each poll wait at most 250 ms for a lock under a 5,000 ms total,
   and release's total is capped at the time left to the preview's deadline, so it can
   never deliver after it. A lock or statement timeout or an exhausted budget rolls the
   transaction back and answers `503 {"code": "preview_busy"}` with `Retry-After: 1`.
   A cancel that cannot be written in its budget answers the refusal the route was
   already giving (`499 preview_cancelled` on disconnect, `503
   preview_runtime_unavailable` at the deadline); the child then stops at its own
   deadline.
4. **No receipt or audit row.** The durable trace is the admission row and the preview
   row; `expire_preparations` sweeps both.
5. **The payload clear is published with every refusal.** Release clears the payload and
   commits that clear whatever it answers: withheld outcomes, a disabled capability, lost
   authority, a workspace or principal mismatch, an expired credential and a stored
   payload that fails strict decoding (`500 preview_internal_error`). A release
   transaction that times out commits nothing, so its payload stays until the sweep, as
   does the payload of a preview whose child finished before a disconnect or the
   deadline cancelled it.

Membership lost while the child runs answers the same generic `404 {"code":
"not_found"}` as membership lost at admission or release.

## Settings and unit edits are platform commands (2026-10-27)

`PUT /api/settings/{key}` and `PUT /api/units/{unit_id}` run on the platform command
rule. Each passes no serializer and serializes on its own lock inside the handler: a
setting update locks its `system_settings` row `FOR UPDATE` before reading the value it
replaces, so the audit row's `before` is the value it overwrote; a unit edit takes
`lock_rate_catalogue_write` first. Both stage their audit row with `strict=True`, so an
audit failure or an `audit_chain_head` timeout rolls the change back whatever
`AUDIT_STRICT` says, and both build the response before the commit. Unit rate validation
checks the command deadline between relations and answers `409 command_busy` when it has
passed. A request that changes nothing issues no `UPDATE`, writes no audit row and, for a
unit, leaves the catalogue epoch alone, and answers `200` with the current state
(ADR-0009). Refusals carry codes: `setting_not_found`; `unit_not_found`,
`base_unit_not_found`, `unit_base_is_self`, `unit_type_mismatch`, `unit_base_cycle`,
`unit_base_chain_cycle`, `conversion_factor_required`, `unit_chain_invalid`,
`rate_unit_invalid`, `rate_catalogue_too_large` and `unit_update_conflict`.

## Plain uploads on the workspace spine (2026-10-28)

`POST /api/upload` without a destination runs through `run_scoped_command` as the
operation `uploads.create`, with its handler in `app/api/upload_commands.py`. The
endpoint streams, hashes and fsyncs the staged file and reserves retained capacity
before the command; the handler locks the target run first, answers or queues, renames
the staged file into place and stages the run and upload audit rows with `strict=True`.
The runner re-checks live workspace authority and run visibility inside its lock,
records the receipt and commits once. A membership lost after admission answers the
generic `404 {"code": "not_found"}` and leaves no row, file or receipt.

The key is minted by the server for each request, so the plain upload takes no
`Idempotency-Key` and never replays; its receipt records the commit. The receipt's
status is the response's: `202` naming the ingestion job for a new upload, an active
duplicate or a forced duplicate, and `200` naming the reused data source for a
completed duplicate. The run timezone backfill on a duplicate commits under that
receipt. A refused upload writes no receipt. `uploads.create` is in
`UNGATED_OPERATIONS`: no capability switches the plain upload off. Its response headers
are unchanged; it carries no receipt headers.

The upload runs under the default command budget. Measured on the development laptop
at the 50 MiB ceiling, the handler took about 0.03 s, the file fsync before the command
under 1 ms and a completed-duplicate answer built from 2,000 legacy columns 0.14 s, so
it stays inline. An upload that waits past the lock timeout on its run, including a
duplicate or attach while another writer holds that run, or that exhausts its budget
before queueing, rolls back, removes its renamed file and answers
`409 {"code": "command_busy"}` with `Retry-After: 1`. This departs from the
2026-08-29 rule in `ingestion-worker.md` that a duplicate always answers its existing
generation: a duplicate that cannot take its run lock in time is refused as busy, and
the client retries. The retained-storage ledger transactions and the `cleanup_failed`
audit stay outside the command.

## Ingestion retry and reprocess are scoped commands (2026-10-28)

`POST /api/ingestions/{job_id}/retry` and `POST /api/ingestions/{data_source_id}/reprocess`
run on `run_scoped_command` as `ingestion.retry` and `ingestion.reprocess`, technician
minimum, both in `UNGATED_OPERATIONS`. Each requires `Idempotency-Key` and scopes its
receipt by it; a repeat answers `Command-Replayed: true` with the job as it now stands.
The handler finds the job or source through the workspace scope inside the command, stages
the job write and one strict `ingestion_job` audit row, and never commits;
`IngestionWorker.operator_retry` no longer commits either. Retry locks only the job row.
The losing active-source violation becomes `409 ingestion_already_active` after the
runner's rollback, and the coded `500 reprocessing_queue_creation_failed` is withdrawn
(`ingestion-worker.md`, 2026-10-28). The upload page's retry button sends its key through
`useReceiptCommand` and keeps the key of an unconfirmed attempt for its retry.

## Unitless review writer removed (2026-10-28)

This amends "Metric mapping and unitless review writers (2026-10-25)". The
workspace-admin unitless confirmation and its two reads
(`/api/runs/{run_id}/dimensionless-review`) are removed with their module and service,
so no HTTP writer creates unit-review metadata. A missing unit is decided by the active
pilot plan's `absent_unit` rule and the mapping writers in
`app/api/endpoints/metric_mappings.py`, followed by a reprocess. The operator writer in
"Historical scientific unit review (2026-09-05)" is the only writer of
`metadata.scientific_unit_review`.

## Access-request decisions are platform commands (2026-10-28)

`POST /api/access-requests/{request_id}/approve` and `/decline`
(`app/api/endpoints/access_requests.py`, with the flush-only service
`app/services/access_requests.py`) are global writers. They run on the platform command
rule with no serializer and no receipt. The exactly-once key is the request's own
`pending` to `approved` or `declined` claim, a conditional `UPDATE`: a repeated approval
answers `409 email_already_exists`, because the email check runs before the claim, and
any decision after a decline answers `409 access_request_not_pending`. Neither writes a
row.

Inside the command, approval loads the request, claims it, creates the password-less
user, its workspace and memberships, any platform-admin grant and any default
retained-storage budget, mints the invite, and stages its identity audit rows with
`strict=True`: account creation, the decision and the invite. Decline claims the request
and stages the decision row with `strict=True`. An audit failure or an
`audit_chain_head` timeout therefore rolls the decision back whatever `AUDIT_STRICT`
says. The serialized response, the profile read and the invite URL are built after the
commit, outside the budget, and the invite email is queued after the commit. A failed
email commits its own `notification` audit row afterwards, apart from the decision.

The decider must be a user: `decided_by_user_id` references `users`, so a service
principal holding platform admin answers `403 platform_admin_required` and writes
nothing. Under `AUTH_MODE=api_key`, where every principal is a service principal,
decisions are unavailable. `AUTH_MODE=disabled` keeps admitting the registered
development persona, which has no credential, when its `user_roles` grant is live.

Refusals carry codes: `access_request_not_found`, `access_request_not_pending`,
`email_already_exists`, `unknown_role` and `access_request_conflict`. Only an integrity
failure from the account and workspace inserts is `access_request_conflict`; one raised
later in the decision, for example while staging audit rows, answers `500`. Every
refusal leaves the request pending, or as it was, with no row written.

The decision audit rows are recorded under target type `access_request`, not `user` as
the 2026-09-02 correction states. The account-creation and invite rows of an approval
are under target type `user`.

## Metric catalog writes are platform commands (2026-10-28)

`PUT /api/metric-types/{metric_id}/quality-rules`, `POST /api/metrics`,
`PUT /api/metrics/{code}`, `DELETE /api/metrics/{code}` and
`POST /api/metrics/{code}/review` (`app/api/endpoints/metrics.py`) run on the platform
command rule. Each passes the same serializer, the transaction-scoped advisory lock
`pg_advisory_xact_lock(advisory_lock_key("metric_catalog"))`, so the five writes run one
after the other and each re-checks live platform-admin authority after the previous one
commits. The lock serializes only these HTTP writers; seeds, canonical-unit adoption and
CSV metric creation do not take it and still rely on the unique `code` and
`(measurement_type_id, version)` constraints.

Each command stages its change, its `MetricRevision` (update, delete, review and quality
rules) and one global audit row with no `workspace_id`, written with `strict=True`, so an
audit failure or an `audit_chain_head` timeout rolls the change back whatever
`AUDIT_STRICT` says. The handler never commits or rolls back. It builds the response,
including the active sub-metrics, before the commit, so a committed write never answers
`500` or `503`; a lock or statement timeout raised while the response is built answers
`409 command_busy` with `Retry-After: 1` and leaves nothing. A request that changes
nothing issues no `UPDATE`, writes no revision or audit row, leaves the catalogue epoch
alone and answers success with the current state (ADR-0009): a repeated `DELETE` of an
inactive metric, a review of a reviewed metric, an update whose fields and `sub_metrics`
equal the stored ones, and a quality-rules replacement whose rules are canonically equal
to the stored ones. There is no receipt and no `Idempotency-Key`; create is keyed by its
generated `code`, and a repeated create answers `409`. Refusals keep their statuses and
`detail` strings. A metric write needs no `X-Workspace-ID`: a platform administrator with
no membership or with several memberships and no selected workspace is admitted.

This narrows "Unconditional workspace boundary (2026-10-12)": the global catalog writers
in this section, like the settings and unit writers above, run under the platform
command rule instead of inside the workspace boundary. In place of the boundary they
hold the live platform-admin grant and the caller's credential to commit, serialize on
the `metric_catalog` lock, commit once under the command budget and record every change
in the hash-chained global audit log.

## Plain uploads take the client key (2026-10-28)

This replaces the minted-key paragraph of "Plain uploads on the workspace spine
(2026-10-28)". `POST /api/upload` requires `Idempotency-Key` with or without a
destination: absent is `422 idempotency_key_required` and outside the runner's pattern is
`422 idempotency_key_invalid`, both before the file is staged or capacity reserved, so a
refused key leaves no file, reservation, row or receipt. The server mints no key.

The receipt's request fingerprint is the target `run_id` and the file's SHA-256, its
sanitised filename, its `file_kind`, `force_reprocess` and the applied interpretation
(timezone, timestamp policy, parser version, ambr options and their fingerprint). The
same key with another file or any of those fields is `409 idempotency_key_mismatch`. A
repeat with the same request answers `Command-Replayed: true` with the original status
and the body rebuilt from the rows its receipt names as they now stand; the repeat's
staged file is removed and its reservation abandoned, so nothing is published twice.
The receipt names the ingestion job (`ingestion_job`) for a new upload, the job
(`duplicate_ingestion_job`) for an active or forced duplicate, and the reused data
source (`data_source`) for a completed duplicate. Every answer, first or replayed,
carries the receipt headers (`Command-Receipt-ID`, `Cache-Control: private, no-store`).
Duplicate content under a new key keeps the rules above. The upload form sends its key
through `useReceiptCommand` and keeps the key of an unconfirmed attempt for its retry,
and the demo-corpus seeder keeps one key per file across its rate-limit retries.

## User administration writes are platform commands (2026-10-28)

The five platform-admin writes in `app/api/endpoints/users.py` are global writers on the
platform command rule, with no receipt: `POST /api/users`, `PATCH /api/users/{user_id}`,
`POST /api/users/{user_id}/invite`, `POST /api/users/{user_id}/memberships` and
`DELETE /api/users/{user_id}/memberships/{workspace_id}`. The invite route was missing
from the 2026-08-22 list.

Each runs through `run_platform_command` with one global identity advisory lock,
`lock_identity_writes` in `app/services/users.py`, as its serializer. The lock is taken
before the live platform-admin re-check, so these five writes run one after another and
two admins deactivating each other cannot deadlock. The re-check share-locks the actor's
identity, session or API key and admin grant until commit: a deactivated actor or a
revoked session or key answers `401 credential_revoked`, a removed grant
`403 platform_admin_required`, and nothing is written. Service principals with the admin
grant and the development persona under `AUTH_MODE=disabled` may write.

The handler stages the domain rows and one identity audit row with `strict=True`, so an
audit failure or an `audit_chain_head` timeout rolls the write back whatever
`AUDIT_STRICT` says. The `PATCH` audit `before` is read from the row after it is locked.
The response, the log values and the invite email are built inside the transaction;
only the email delivery is queued after the commit, and no statement runs after it. A
lock wait, statement timeout or exhausted budget answers `409 command_busy` with
`Retry-After: 1` and commits nothing.

A write that changes nothing writes no audit row and answers `200` with the account:
revoking a membership that is already inactive, granting the role an active membership
already has, or a `PATCH` whose fields already hold the requested values and sets no
password. A password set and an invite, which always mints a new link, are changes.
Two concurrent first grants of one membership run one after the other under the lock;
the second finds the row and answers `200`. A target that no longer exists answers
`404 user_not_found`, including a `PATCH` whose target is deleted before it is locked.

## Remaps and remap reversals are queued commands (2026-10-28)

Decided 2026-10-27 for issue #1340. This changes the audit-log replay of the remap and reverse routes in "Mapping and
curation writes require the key (2026-10-27)". `curation.remap_mapping`,
`curation.remap_column` and `curation.reverse` run on `run_scoped_command` with
`minimum_role="scientist"` and no capability, and require `Idempotency-Key`. A remap,
or the reversal of a remap, stages only the queued single-attempt ingestion job, its
strict audit row and a `202 ingestion_job` receipt; reversing any other action commits
on the runner as the other curation writes do and records a `curation_action` receipt.
A source with an active generation answers `409 ingestion_already_active`, including
when two admissions race on the active-source index.

`app/workers/ingestion.py` owns the remap and reversal writes and their one revision
increment. This replaces the `app/api/endpoints/curation.py` owner of the
"metric-remap requests and reversal of a remap" row in the 2026-08-29 revision duties.

## Credential writers (2026-10-28)

The public credential writes are global writers outside the workspace spine and the
platform command rule: `POST /api/auth/login`, `/api/auth/logout`, `/api/auth/refresh`,
`/api/auth/demo`, `/api/auth/request-access`, `/api/auth/accept-invite` and
`/api/auth/password-reset`. They take no `X-Workspace-ID`, no `Idempotency-Key` and no
receipt. `POST /api/auth/forgot-password` writes no row.

Each runs through `run_credential_command` (`app/api/credential_commands.py`), which
runs the handler in the platform runner's bounded single-commit transaction
(`execute_bounded_command`) with no authority re-check and commits once. The handler
re-checks the credential it was given after locking the account: the password or token,
that the account is active, and that a refresh, invite or reset token has not expired
while it waited. A lock wait, statement timeout, deadlock or exhausted budget answers
`503 auth_service_busy` with `Retry-After: 1` and commits nothing; any other database
error answers `503` and commits nothing. Sign-out clears its cookies and answers `204`
even when the revocation is busy or fails.

Rows written:

- `user_sessions`: sign-in, demo entry, invite acceptance and password reset open a
  family; refresh rotates one; sign-out revokes one; invite acceptance and password
  reset revoke every older family of the account (`password_changed`); a detected
  reuse, an exceeded session cap or an unsafe demo account revokes on refresh.
- `users.password_hash`: the sign-in rehash of a superseded hash, invite acceptance
  and password reset.
- `access_requests`: one pending row per request for an address with no account and no
  pending request.
- `audit_logs`: one identity row, `invite_accepted` or `password_reset`, staged last
  with `strict=True`, so an audit failure or an `audit_chain_head` timeout rolls the
  replacement back. Session lifecycle and the sign-in rehash write no audit row.

A refresh refused for reuse, an exceeded session cap or an unsafe demo account commits
its revocation before it answers `401`; every other refusal commits nothing. The
response principal and cookie values are read inside the transaction, the
access-request notification is rendered there and only queued after the commit, and no
statement runs after it.

Lock order is account, then family: sign-in, demo entry and password replacement lock
`users` for update, refresh share-locks it, and both take `user_sessions` after. The
user administration writes take the identity advisory lock and then lock the target
`users` row for update before any membership or session row.

## Delegated credential revocation (2026-11-06)

`delegated_credentials.revoked_at` and `revoked_reason`, with a `delegated_credential`
audit row in the credential's workspace, gain these writers beside the holder's
`POST /api/api-tokens/{token_id}/revoke`:

| Source | Writes | Workspace duty |
| --- | --- | --- |
| `app/api/endpoints/api_tokens.py`, `POST /api/workspace-api-tokens/{token_id}/revoke` | One credential of any member | `run_scoped_command` with the `admin` floor; the credential is looked up in the active workspace only, so another workspace's is the generic `404` |
| `app/api/endpoints/users.py`, `POST /api/users/{user_id}/api-tokens/{token_id}/revoke` | One credential of the named account, in any workspace | Platform command with `lock_identity_writes`; the audit row takes the credential's workspace |
| `app/api/endpoints/users.py`, `DELETE /api/users/{user_id}/memberships/{workspace_id}` | The account's credentials in that workspace | Revoked in the membership command, before the membership row changes |
| `app/api/endpoints/users.py`, `PATCH /api/users/{user_id}` | On deactivation, the account's credentials in every workspace | Revoked in the same command as the account change |
| `app/db/ensure_demo_user.py --deactivate` | The demo account's credentials | Same transaction as the deactivation |
| `app/db/corpus/replace.py` | Every credential in the retired workspace | Same transaction as the archive, after the workspace row is locked |
| `alembic/versions/0051_revoke_suspended_credentials.py` | Credentials already suspended at upgrade | One audit row each in the credential's workspace |

`docs/contracts/delegated-credentials.md`, "Lost authority revokes, and admins revoke
(2026-11-06)", holds the rules and refusals.

## Lifecycle moves through one table (2026-11-07)

Classifying a legacy study as archived records `archived_from_status` with its one change,
audit row and receipt, and invents no milestone time (`study-planning.md`, "Lifecycle
moves through one table"). Binding and moving a run into a planned study start it through
the same transition helper as `start`, inside the binding's one change, audit row and
receipt.

## One pending access request and approval replay (2026-11-07)

Decided for issue #1756. This amends "Access-request decisions are platform commands
(2026-10-28)" and the `access_requests` row of "Credential writers (2026-10-28)".

The database holds at most one pending request per address:
`uq_access_requests_pending_email` is a unique index on `lower(btrim(email))` where
`status = 'pending'`. `POST /api/auth/request-access` inserts under a savepoint; a submit
that loses the race on that index answers `202 received` and sends no notification,
exactly as a submit for an address that already has a pending request or an account.
Revision `access_pending_20261107_01` declined every older duplicate pending request
before building the index, keeping the newest, with `decided_at` set, no decider and no
audit row.

`POST /api/access-requests/{request_id}/approve` accepts an optional `Idempotency-Key`.
Platform commands still write no receipt: the request row is the receipt. Approval
stores the key and the canonical request hash in `approval_idempotency_key` and
`approval_request_hash`, and the invite's expiry in `invite_expires_at`. The same decider
sending the same key and options again answers `200` with the original body and
`Command-Replayed: true`, writes nothing and sends no email. The same key with other
options is `409 idempotency_key_mismatch`; another key, or none, still answers
`409 email_already_exists`. The invite is never stored: it is signed from the request's
id, decision time and expiry, so a replay signs the identical link. A replayed link is
as live as the original, and dies when the account's password is set.

## Invite and reset links are revocable (2026-11-07)

`users.link_generation` is the generation every live invite and reset link carries, in
its `lgn` claim beside the `pwf` credential fingerprint. A link whose generation or
fingerprint no longer matches the account answers `400 invalid_invite` or
`400 invalid_password_reset`. These writers raise the generation, so each retires every
earlier invite and reset link of the account:

| Source | When |
| --- | --- |
| `app/api/endpoints/users.py`, `POST /api/users/{user_id}/invite` | Before the new link is signed, in the same platform command |
| `app/api/endpoints/auth_recovery.py`, `POST /api/auth/forgot-password` | Before the new link is signed, in one credential command; an account deactivated meanwhile is mailed nothing |
| `app/api/endpoints/users.py`, `PATCH /api/users/{user_id}` | On deactivation, so reactivating revives no earlier link |
| `app/api/endpoints/auth_recovery.py`, `POST /api/auth/accept-invite` and `/api/auth/password-reset` | When the redeemed link sets the password |

`POST /api/auth/forgot-password` now writes `users.link_generation` through
`run_credential_command`; this replaces "writes no row" in "Credential writers
(2026-10-28)". Access-request approval signs its invite at the new account's starting
generation, 0, and does not raise it, so a replayed approval signs the same live link.

`POST /api/users/{user_id}/invite` refuses an account that has a password with
`409 user_has_password` and writes nothing; that account resets its password instead.
This replaces "an invite, which always mints a new link" in "User administration writes
are platform commands (2026-10-28)" for such an account.

Links signed before the generation existed carry no `lgn` claim and stopped working when
revision `link_generation_20261107_01` applied.

## Operator membership writes are audited (2026-11-07)

Every operator command that grants, re-roles or reactivates a membership stages the same
`membership_assigned` row as `POST /api/users/{user_id}/memberships`, through
`assign_recorded_membership` (`app/services/users.py`), with `strict=True` and in the
command's own transaction. A grant that changes nothing records nothing, and a command
that rolls back keeps no row.

| Source | Audit actor |
| --- | --- |
| `app/db/bootstrap_admin.py` | `bootstrap_admin` |
| `app/db/ensure_demo_workspace.py` | `ensure_demo_workspace` |
| `app/db/ensure_demo_user.py` | `ensure_demo_user` |
| `app/db/corpus/replace.py`, through `load_demo_corpus --replace` | the `--actor` value |

A corpus replacement records each account's move as `membership_revoked` in the retired
workspace, then `membership_assigned` with the same role in its replacement. A
service-principal membership it moves is excluded and not recorded, because `TargetType`
has no service-principal member to name it by.

These commands run with no principal, so they do not use `run_platform_command` or
`execute_platform_command`, which re-check a live platform-admin credential. The
development seed (`app/db/seeds/runner.py`), which refuses outside `ENV=development`,
writes its persona memberships without audit.

`app/db/bootstrap_admin.py` also records the account it creates with the row
`POST /api/users` writes (`record_user_created`, `via` `bootstrap_admin`, with its
`admin` platform role), and an `admin` grant to an account that already existed, under
`--force-add`, as a `user` update with `event` `platform_role_granted`. No API command
grants a platform role to an existing account, so that event is new. A re-run that grants
nothing records nothing. This replaces the 2026-09-02 correction's statement that
`app/db/bootstrap_admin.py` writes no audit row.

## A reset request never retires an invite (2026-11-07)

Anyone may send `POST /api/auth/forgot-password`, so it no longer raises
`users.link_generation`. Reset links carry `users.reset_generation` in their `lgn` claim;
invite links still carry `users.link_generation`. `POST /api/auth/forgot-password` raises
only the reset generation, so it retires every earlier reset link of the account and no
invite; this replaces its row in "Invite and reset links are revocable (2026-11-07)". It
still mails an account that has not accepted its invite a reset link, which sets the
password and so retires that invite when used. The other writers in that table raise
both generations.

Both generations only move forward: `chk_users_link_generations_nonnegative` keeps them
at 0 or more, and the trigger `users_guard_link_generations` refuses an update that
lowers either with SQLSTATE `23514`. Revision `link_forward_20261107_01` started each
account's reset generation at its link generation, so every reset link live before it
stayed live.

## Closed session revocation reasons (2026-11-07)

`user_sessions.revoked_reason` is one of `SessionRevocationReason`
(`app/models/core.py`), and a CHECK refuses any other value: `logout`, `reuse_detected`,
`password_changed`, `deactivated`, `lifetime_exceeded`, `demo_unsafe` and `unrecorded`.
No writer records `unrecorded`; revision `session_revocation_20261107_01` set it on a
revoked family that had no reason.

## Revocations and access decisions are final in the database (2026-11-08)

Decided 2026-11-08 for #1912. Revision `terminal_guards_20261108_01` adds two guards that
raise SQLSTATE `23514`. `fermplot_guard_user_session_revocation` refuses any change to a
revoked family's `revoked_at` or `revoked_reason`, so a family is never un-revoked and
keeps its first reason. `fermplot_guard_access_request_decision` refuses any status move
out of `approved` or `declined`. Every writer already obeyed both: session writers revoke
only a live family under its row lock, and a decision is a compare-and-set from
`pending`. A decided request still takes its approval's later columns and the `SET NULL`
of a deleted account.

## Access decisions are the only access request moves (2026-11-08)

Decided 2026-11-08 for #1931. Revision `guard_allowlists_20261108_01` replaces
`fermplot_guard_access_request_decision` so it allows a status change only from `pending`
to `approved` or `declined`, the two moves `_claim_pending` (`services/access_requests.py`)
makes, and refuses every other change, including one to a status added to the vocabulary
later, with SQLSTATE `23514` and the message `access request <id> cannot move from <old>
to <new>`.
