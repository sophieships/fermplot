# Scientific workbench release rehearsal — R2

This is the deployment and rehearsal plan for the R2 scientific workbench release on
top of the already-merged canonical-unit release. It states what the release changes,
the order an operator runs it in, what has been measured, and what has not. It is a
plan, not a certification: the release cannot be certified until the open items in the
final section are closed.

Structure and procedure follow [the canonical-unit release
rehearsal](scientific-data-rollout-20260905.md); its drained-window procedure is
reused rather than restated, and only the differences are described here.

## Preconditions

The already-merged canonical-unit release is `origin/main` at `dbb769b7`, whose schema
head is `sample_imports_20260905_01`
(`backend/alembic/versions/0015_stable_sample_imports.py`). This plan assumes beta is
deployed at that head with the reviewed canonical plan
(`docs/ops/canonical-unit-plan-20260905.json`) already applied. Confirm it before
anything else:

```bash
ssh fermPlot_11.29.23 'docker exec fermplot-db psql -U fermplot -d fermplot -Atc "select version_num from alembic_version"'
```

If the answer is anything below `sample_imports_20260905_01`, run
[the canonical-unit procedure](scientific-data-rollout-20260905.md) to completion
first. This plan does not repeat it and does not cover a combined window.

Step 2 of that procedure required growing beta's 20 GB gp3 volume to 80 GB. Verify the
volume size, filesystem free space and the mounted device again here; this release adds
retained scientific input files to the same volume as the database, and the retained
storage floor has to be chosen with the database's own peak in mind
([retained storage](retained-storage.md), "Measure").

## Versions this release pins

| Item | Value |
| --- | --- |
| Candidate source | `b7e351ca` (`refactor(experiments): drop the dead response capability field`) |
| Deployed source before the window | `dbb769b7` (`origin/main`) |
| Schema head before | `sample_imports_20260905_01` |
| Schema head after | `job_failure_detail_20260906_01` |
| Images | `ghcr.io/sophieships/fermplot-backend` and `-frontend`, pinned `sha-<short>` tags from `make publish-images` |
| Catalogue | the reviewed pilot plan registered and activated in the window; digest recorded at registration |

The gap between the deployed head and the candidate head is thirteen revisions, read
from `backend/alembic/versions/`:

```
sample_imports_20260905_01        (0015, deployed)
  study_planning_20260905_01      (0016)
  acquisition_identity_20260905_01(0017)
  experiment_binding_20260905_01  (0018)
  scientific_catalog_20260905_01  (0019)
  study_lifecycle_20260905_01     (0020)
  upload_destination_20260905_01  (0021)
  retained_inputs_20260905_01     (0022)
  response_jobs_20260905_01       (0023)
  storage_ops_20260905_01         (0024)
  completion_pins_20260905_01     (0025)
  preview_control_20260905_01     (0026)
  preview_delivery_20260906_01    (0027)
  job_failure_detail_20260906_01  (0028, head)
```

`0017_acquisition_identity.py` is the one to plan the window around. It rewrites every
row of `measurements_raw`, `measurements_normalized` and `measurements` — 6,247,992
rows in each on the 2026-09-05 beta backup, per the data checks in the canonical-unit
rehearsal — and builds a JSONB `observation_origin` value on the curated table while
doing it. No rehearsal of this revision against a restored beta backup exists. The
comparable single revision in the previous release (run origin) logged 20,430 seconds
on a 32 GiB Mac. Treat the duration of this window as unmeasured until it has been
rehearsed; see the open items.

## Compose topology change

The release adds a third backend-image service. `docker-compose.base.yml` and
`docker-compose.prod.yml` define `response-runtime`, running
`python -m app.workers.response_runtime`: a watchdog plus one supervisor subprocess
that claims response jobs and runs each attempt in a contained child. It refuses to
start on any host without Linux pidfd support, so it exists only in the Linux backend
image ([response runtime](response-runtime.md)). Beta's container count in the health
checks of [deployment](deploy-production.md) becomes six — `db`, `backend`, `worker`,
`response-runtime`, `frontend`, `nginx` — not the four that section still names.

`scripts/check-worker-compose.py` enforces that `response-runtime` shares the backend's
image, the `unless-stopped` restart policy and the same `/app/storage` mount source, and
it counts the runtime's four unpooled connections into the budget. It checks the
development overlay's storage mounts too, so a local stack cannot drift from the
deployed shape.

Two rules govern where storage is mounted.

**Device identity.** Retained capacity is bound to the `st_dev` of the upload root as
the process that applied the capacity plan saw it. `backend/app/services/retained_storage.py`
refuses with `retained_capacity_volume_mismatch` when a caller's root reports a
different device. Every process that writes retained evidence — API, ingestion worker,
response runtime, and the one-off operator containers — must therefore see the same
device at `/app/storage/uploads`. A macOS-native process cannot share a capacity row
with Linux containers; the R2 acceptance stack proved this the hard way and moved the
API and ingestion worker into containers to get a working topology.

**Shared parent.** The file exclusion that fences retained publication against source
replacement and volume reset does not live under `uploads`. `retained_file_exclusion`
in `backend/app/services/retained_storage.py` puts its lock directory at
`root.parent / ".fermplot-evidence-locks-<sha256 of root>"`, i.e. under `/app/storage`,
not `/app/storage/uploads`. [Retained storage](retained-storage.md) states the
consequence plainly: mounting only `uploads` gives different containers different
locks. All three services therefore mount the storage **parent**:
`${FERMPLOT_DATA_ROOT:-/srv/fermplot}/storage` at `/app/storage` in production, the
`fermplot_storage` named volume elsewhere, with `UPLOAD_STORAGE_DIR` unchanged at
`/app/storage/uploads`. `make retained-linux` already mounts the parent the same way
(`backend/app/db/retained_linux.py`), so operator containers match without further
change.

### Host directory move

Beta's existing `/srv/fermplot/uploads` becomes `/srv/fermplot/storage/uploads`. Do this
in the drained window, after the drain and the final backup and before starting the new
images, so nothing is writing to the directory while it moves. On the box:

```bash
sudo mkdir -p /srv/fermplot/storage
sudo mv /srv/fermplot/uploads /srv/fermplot/storage/uploads
sudo chown 999:999 /srv/fermplot/storage /srv/fermplot/storage/uploads
ls -ln /srv/fermplot /srv/fermplot/storage
```

`999:999` is `appuser:appgroup` in the backend image; the parent needs it too, because
the exclusion lock directory is created on demand inside `/app/storage` by whichever
container writes retained evidence first, and a container cannot chown its own mount.
`mv` within one filesystem is a rename, so it neither copies bytes nor changes inode
identity, and the upload root keeps the same `st_dev` — an existing retained capacity
row stays valid. Nothing recreates `/srv/fermplot/uploads`; a stale directory left
behind means the move was a copy, and the two copies will diverge.

Compose creates a missing bind source itself, so a box where the move was skipped
starts with an empty `/srv/fermplot/storage` owned by root and every upload fails with
`EACCES` while the old directory sits untouched beside it. Confirm the listing above
before starting the stack.

## Operator sequence in a drained window

Steps 1 through 3 and step 8 of the [canonical-unit
procedure](scientific-data-rollout-20260905.md) apply unchanged: review the release,
run `make ci` and `make ci-scale` on the exact release commit, publish pinned image
tags, keep the previously deployed tag and a verified backup, check volume headroom,
block external traffic, stop `nginx`, `backend` and `worker` while leaving `db` up,
confirm no old transaction or worker attempt remains, and take the final backup after
the drain with its checksum verified by a restore. `response-runtime` is stopped for
the same reasons and by the same means; it is a new writer, so a rollout that leaves it
running during migration is not drained.

Then, in order:

1. **Move the storage directory.** Run the host move described above and confirm the
   ownership listing. The one-off migration and operator containers below already mount
   the new parent, so this comes first.

2. **Migrate stage by stage.** Use one-off containers with the pinned backend image and
   the owner `MIGRATION_DATABASE_URL` from `.env.prod`, bypassing the ordinary
   entrypoint so the migration cannot also start the API, exactly as the canonical-unit
   procedure's "One-off production commands" section shows. Verify
   `statement_timeout` and `lock_timeout` on the owner connection before starting.
   Run `alembic upgrade acquisition_identity_20260905_01` first and let it commit; the
   whole-table rewrite is the expensive part and isolating it keeps the rest of the
   chain out of the same transaction. Then `alembic upgrade head`. Record wall time,
   free space, database and WAL size across both. Finish with `alembic current` — the
   stamp must read `job_failure_detail_20260906_01` — and `alembic check`. Never stamp
   or hand-edit migration history.

3. **Configure retained storage.** Measure first, review, then apply, per
   [retained storage](retained-storage.md):
   `make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --output /private/retained-new'`
   publishes `measurement.json` and a `plan-template.json` whose
   `minimum_free_bytes`, `retained_limit_bytes` and `rationale` are null until an
   operator fills them. Apply with `--apply`, `--expected-digest`, `--actor` and
   `--reason`. Run both from a container that sees the shared `/app/storage` parent, or
   the capacity row records the wrong device and every subsequent upload is refused.
   The database and its backups live on this filesystem, so their peak and growth belong
   in the chosen floor.

4. **Register and activate the pilot catalogue.** `make pilot-catalogue` prints the
   snapshot and its `catalogue_digest`; the pilot scientist reviews metric meanings,
   bases and exact unit ratios and supplies a plan naming that digest. Validate with
   `--plan`, then `--register --actor` and `--activate --actor`
   ([pilot catalogue](pilot-catalogue.md)). Without an active registered plan, recompute
   admission refuses with `pilot_plan_inactive`. The reviewer string is an operator
   assertion; a synthetic one is not a scientist approval, and any catalogue change
   stales every registration and every result computed under it.

5. **Inventory historical evidence.** Run `make scientific-readiness` in inventory mode
   against the workspace and the reviewed plan, review the manifest and digest, and
   apply only the batches that were reviewed ([scientific
   readiness](scientific-readiness.md)). Inventory is read-only and is the default; the
   apply step refuses pending or running source jobs, which is another reason it belongs
   in the drained window.

6. **Start services and activate the capability.** Start `backend`, then `worker`,
   `response-runtime` and `frontend`. The six workbench flags are read from the server
   and default to `false`; each accepts only `true` or `false`, compose passes the same
   values to all three backend services, and all of them restart after a change
   ([workbench capabilities](workbench-capabilities.md)).
   `FEATURE_RESPONSES_ENABLED=true` means: response routes are admitted, and every
   claimed attempt that finds the flag false fails closed with `capability_disabled`.
   It does not grant a workspace role, approve a catalogue, or set an allowance.
   Enabling any capability without `WORKSPACE_ENFORCEMENT_ENABLED` refuses API startup,
   and so does enabling a capability the build does not implement — which `responses`
   currently is, see the open items.

   `responses` stays default-off until three things are recorded: the pilot scientist's
   approval of the catalogue plan registered in step 4, the reviewed retained-storage
   allowance applied in step 3, and the browser and pilot acceptance walkthrough. Until
   then the deploy runs with the flag `false` and the release is a schema and topology
   deploy only.

## Verification after start

Run the [deployment](deploy-production.md) health checks first — six containers up,
`backend` and `frontend` healthy, `/` 200 and `/api/auth/me` 401 through both proxy
hops, `random_page_cost` still `1.1`, real client IP surviving Cloudflare — then the
schema stamp, then the workbench surfaces. Every route below is in
`docs/contracts/workspace-route-permissions.json` and was exercised against the
candidate by the R2 acceptance stack:

- `GET /api/capabilities` — reports the session workspace, effective operations and
  schema digest; `responses.enabled` must match the intended flag state.
- `POST /api/experiments/{id}/responses/recompute` for one authored response over a
  small run set, then `GET /api/response-jobs/{job_id}` until it is terminal. A
  `succeeded` job is the first proof the runtime, the capacity row and the active plan
  agree.
- `GET /api/experiments/{id}/matrix` — values present with `freshness=current`.
- `POST /api/experiments/{id}/responses/preview` — 200 with a computed value and
  `committed=false`. A preview payload is surrendered exactly once
  (`preview_delivery_20260906_01`), so a second request creates a fresh attempt rather
  than replaying the first.
- `GET /api/experiments/{id}/summary` — per-block statistics over the eligible units.
- A completion transition, then `GET /api/experiments/{id}/completion-snapshots`.
- `GET /api/experiments/{id}/export?representation=matrix&format=csv`, and again with
  `format=json&completion_snapshot_id=...`. `experiment_export.py` accepts
  `representation` in `design|matrix` and `format` in `json|csv`.
- `POST /api/scientific-queries/estimate` and `POST /api/scientific-queries` for one
  bounded series read.

Command routes require an `Idempotency-Key` and an `If-Match` carrying the experiment
ETag; the preview and query routes do not.

## Rollback

The rollback rules of [deployment](deploy-production.md) section (h) hold and are
tightened by the size of this chain. Pin the previous `sha-<short>` tag in `.env.prod`,
pull and `up -d` to move code back. **Do not downgrade across the revision boundary.**
The baseline refuses downgrades, the chain includes a whole-table rewrite and new
immutability triggers, and `docs/pre-v0-1-migration-policy.md` makes the history
append-only. Recovery across the schema change is a restore of the verified backup into
an isolated or replacement database plus the matching old image, followed by a recount
and health check before traffic reopens. Never edit `alembic_version` by hand.

A failure part-way through the chain leaves the first invocation committed at
`acquisition_identity_20260905_01`. Keep writers stopped, retain logs and the backup,
read the actual stamp, and decide whether a retry is valid before doing anything else.
Retained files complicate this: files are finalised before their database references,
so a restore that predates the retained writes leaves unreferenced blobs on the volume,
which is the safe direction, while a database restored ahead of its files is not
recoverable. Restore the volume and the database from the same coherent backup epoch.

## Capacity

| Bound | Value | Source |
| --- | ---: | --- |
| Per-attempt retained reservation | 2 GiB | `RESPONSE_MAX_RETAINED_BYTES` in `.env.example`; `MAX_RETAINED_BYTES` in `backend/app/services/retained_storage.py` |
| Concurrent attempts per workspace | 2 | `ACTIVE_LIMIT_PER_WORKSPACE` in `backend/app/services/scientific_admission.py` |
| Queued preparations per workspace | 500 | `QUEUE_LIMIT_PER_WORKSPACE`, same file |
| Job child address space | 512 MiB | `CHILD_ADDRESS_SPACE_BYTES` in `backend/app/workers/response_supervisor.py` |
| Preview child address space | 1 GiB | `PREVIEW_ADDRESS_SPACE_BYTES` in `backend/app/workers/preview_supervisor.py` |
| Attempt SQL / wall deadlines | 300 s / 600 s, absolute from the claim | `.env.example` |
| API pool ceiling | 10 | `docker-compose.prod.yml` |
| Ingestion worker pool ceiling | 3, plus one LISTEN connection outside the pool | `docker-compose.prod.yml`, `.env.example` |
| Response runtime connections | 4, unpooled | `scripts/check-worker-compose.py` |
| Projected against PostgreSQL's 100 | 17 of the 80 left after the 20-connection operator reserve | `scripts/check-worker-compose.py` |

The reservation is charged up front, per attempt, before any evidence is written. Two
concurrent attempts in one workspace therefore reserve 4 GiB, and a workspace allowance
below that fails jobs terminally with `storage_refused` rather than queueing them. Set
the reviewed allowance to at least twice `RESPONSE_MAX_RETAINED_BYTES`, or lower
`RESPONSE_MAX_RETAINED_BYTES` deliberately and record why. `storage_refused` is
terminal: a fixed allowance does not resume the failed jobs, and each needs an explicit
new recompute.

The address-space caps are enforced by the child on itself with `RLIMIT_AS` before it
reports its identity, so they cover scripted work too. A child that exceeds its cap
fails closed. Raise either cap only with evidence of what needed the memory.

Beta is a t4g.medium with 4 GiB of RAM. Two job children at 512 MiB, a preview child at
1 GiB, the API, the ingestion worker and PostgreSQL do not obviously fit that budget
together, and no measurement of the combined resident set on beta exists. The
concurrency limit, not the address-space cap, is what has to be sized for that host.

## Restore evidence, and what it does not prove

The P20a lane ran the Linux restore rehearsal end to end on 2026-09-06 at commit
`261532d6` against `postgres:16-alpine` (server 160014), recorded in [retained
storage](retained-storage.md). `linux-rehearsal.json` records `result: PASS` with
`source_connections_disabled_before_restore: true`; `restore-proof.json` records
`live_scientific_queries: 0`, `devices_differ: true`, `same_mount_path: true`,
`first_binding_of_restored_copy: true`, `device_update_rejected: true`, nonmember and
revoked-membership `404`, revoked-session `401`, restored schema revision
`storage_ops_20260905_01`, and 3 restored files over 6,212 bytes. The run took 15.8
seconds inside a 600-second window.

That is synthetic local evidence. It proves the restore logic, the device rebinding
refusal and the authorisation boundary on a restored copy. It does not prove:

- durability, since the destination was a 128 MiB tmpfs that died with its container;
- fsync ordering under real block storage;
- any bundle above a few kilobytes, let alone a beta-sized one;
- deadline behaviour, since the window was never approached;
- server disaster recovery, which is P20b and has not started.

The restored revision was `storage_ops_20260905_01` (0024), four revisions below this
release's head, so the rehearsal did not cover 0025 through 0028 either.

## Open before this release can be certified

1. **`responses` is not an implemented capability at `b7e351ca`.**
   `IMPLEMENTED_CAPABILITIES` in `backend/app/core/capabilities.py` is
   `frozenset({"planning"})`, so `FEATURE_RESPONSES_ENABLED=true` makes
   `configured_capabilities()` raise `Capabilities are unavailable in this build:
   responses` on every request and refuse API startup. The R2 acceptance stack only
   worked through an out-of-tree import shim. Until this frozenset admits `responses`
   and the tests that monkeypatch it are updated, no unmodified deployment can serve
   these routes, whatever the flag says.

2. **Scientist review of methods and catalogue.** No reviewed production pilot plan
   exists. The only registered plan on record is the acceptance stack's, whose reviewer
   string is literally `synthetic acceptance (not a scientist approval)`.
   `docs/contracts/scientific-specifications.md` also still records preliminary
   scientist review as pending.

3. **Pilot walkthrough.** The acceptance stack verified every R2 route over HTTP and
   through the frontend proxy, but no in-browser click-through, screenshot or visual
   confirmation of the responses UI was captured, and no scientist has walked the flow.

4. **P20b durable server restore.** Not started.

5. **Measured envelope.** There is no rehearsal of `0016` through `0028` against a
   restored beta backup, so the window has no duration, lock, WAL or free-space
   evidence — and `0017` rewrites three 6.2 M-row tables. There is also no measured
   resident-set figure for the six-container topology on a 4 GiB t4g.medium. Both are
   prerequisites for choosing the maintenance window and the retained-storage floor,
   and neither can be inferred from the canonical-unit rehearsal.
