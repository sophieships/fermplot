# Scientific response jobs and retained inputs

Lifecycle, worker fencing, retained input manifests, pilot catalog plans, prepared matrices, and unsaved previews for response calculations.

## Trusted pilot catalog plan

Response execution requires an active registered pilot catalog plan approving the metric, canonical unit, source units, absent-unit policy (`adopt_canonical` or `withhold`), and any rate basis/fit rules. Registrations are immutable; activating a registration advances the singleton control pointer under lock and audit. A stale plan (catalog changed since registration) refuses response admission.

## Response authoring, recompute, and refresh

- **Authoring:** `PUT /api/experiments/{experiment_id}/responses` validates the full response batch under scientist role, `Idempotency-Key`, and `If-Match`, creating new immutable specification versions on definition changes.
- **Explicit recompute (`POST …/responses/recompute`):** scientist command selecting up to `512` runs and `12` active spec versions (`≤ 6,144` pairs). A workspace holds at most `500` queued response jobs; a request that does not fit is refused whole with `queue_capacity_exceeded`.
- **Automatic view refresh (`POST …/responses/refresh`):** separate scientist command triggered when opening an editable analysis with stale cells; `GET` reads never mutate state or enqueue jobs.
- **System refresh and recompute:** the worker monitors evaluator/resolver versions, balance method versions, catalog epoch, and active pilot plan. When that generation changes, the internal [system identity](../../GLOSSARY.md#workspaces-and-identity) enqueues receipted refresh jobs for stale pairs in `planned`, `active`, and `completed` experiments (skipping archived experiments, archived runs, removed references, and retired responses). Database constraints restrict system-identity receipts to that single operation, and role checks and global commands refuse the identity. A refused system command writes a `refuse` audit row in a separate transaction, and only a system-credential job publishes to a completed experiment's live pointer. Deactivating the identity rejects command replay and fails queued system jobs with `authority_revoked`. A dedicated confined identity avoids attributing automated refreshes to a person, breaking when a user leaves, or granting a service principal workspace-wide roles.

## Job execution, leases, and fencing

Every background job (`ingestion`, `response`, `preview`, `artifact_materialization`, `source_profile_tables`) is a row in `jobs` (`queued`, `running`, `succeeded`, `failed`, `cancelled`) governed by `JOB` (`backend/app/core/job_status.py`) and PostgreSQL trigger `fermplot_guard_job`.

- **Receipt coupling:** receipted jobs commit in the same transaction as their command receipt and cascade if that receipt is deleted. Unreceipted jobs (response previews, operator ingestion) carry a null receipt ID.
- **Deduplication and slots:** at most one `queued` or `running` job per `(workspace, kind, dedupe_key)` (`409 job_already_live`). Per-workspace slot pools bound concurrency without starving other workspaces; a job holds its slot until both execution and its registered PostgreSQL backend finish (a stopped heartbeat does not prove database work ended).
- **Lease fencing and deadlines:** each worker claim issues a fresh `lease_token`. Deadlines are policy-specific (`backend/app/core/attempt_policies.py`): `response` and `artifact` claims enforce fixed SQL and wall deadlines (never extended). By contrast, `ingestion` claims carry no fixed SQL or wall deadline, so a live transaction holding locks past lease expiry blocks reaping (see [ingestion worker liveness](../ops/ingestion-worker-liveness.md)). Heartbeats, backend registration, `finish`, and `release` require the active token; superseded owners write nothing. System jobs re-check live initiating authority across command replay, resolution, preparation, storage, and final publication, committing final publication in the same transaction as `finish`.
- **Cancellation and reaping:** cancelling a `queued` job ends it immediately; cancelling a `running` job sets `cancel_requested_at` (with `If-Match` on `control_revision`) so the worker aborts on its next heartbeat. `reap` recovers lapsed leases (requeuing while attempts remain or failing with `lease_expired`), expired wall deadlines (`deadline_exceeded`), and orphaned backends.
- **Closed failure codes:** response jobs fail only with codes in `ResponseFailureCode` (`backend/app/core/response_job_status.py`).

## Retained scientific inputs and storage

Each durable response execution produces an immutable `AnalysisRun` + `AnalysisResult` plus checksummed, immutable input chunks and a JSON manifest (`schema_version` 1 for scalar, 2 for balance) recording:

- run revision, effective specification, catalog and approval digests, evaluator/resolver digests, window/alignment proof, analysis choices, and censoring bounds (or balance run facts, calibrations, gas forms, and repeat-assay pools).
- **Authenticated replay:** replaying a historical result authenticates the stored source and chunk bytes against their digests and runs strictly from frozen manifest inputs. Replay refuses tampered bytes (even for unresolved outcomes) and incompatible implementation digests.
- **Storage admission and reconciliation:** before reserving bytes, admission locks volume capacity, workspace budget and then the job and verifies the claim token. Writers make chunks durable before publishing database pointers. Cleanup requires exclusive volume ownership and no live references to the uncommitted files. Reconciliation scans by creation time and ID, keeping the charge if cleanup is uncertain or a backend remains registered after the job ends. Exhausting quota refuses new writes without deleting existing evidence.
- **Live pointer vs. history:** `experiment_response_results` points to the current published result per `(experiment, response, run)`. New executions advance the pointer while retaining earlier executions and recording `response_value_changes` deltas. Pending or failed refreshes leave the last published value visible with its freshness status.

## Prepared matrix, summaries, and previews

- **Prepared matrix (`GET …/matrix`) and summaries (`GET …/summary`):** read one bounded detached snapshot of current pointers, planned design context, factor columns, sorting/filtering, and descriptive statistics without evaluating methods or scanning observation tables. Completion freezes the prepared matrix into the completion snapshot (`≤ 12` active responses).
- **Unsaved preview (`POST …/responses/preview`):** evaluates an unsaved `ScientificSpecV1` for one run using the same streaming core as retained execution without persisting chunks, receipts, or results. Bounded to a `10 s` total deadline (`5 s` SQL, `250 ms` locks) under the shared interactive preparation admission allowance; the caller receives a prepared payload at most once. A late caller discards it under a separate cleanup budget and receives a deadline refusal.
