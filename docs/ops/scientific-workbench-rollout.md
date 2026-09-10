# Scientific workbench rollout

Use this alongside [production deployment](deploy-production.md) for a workbench
schema or topology change. Record the actual deployed image, schema stamp, mounted
volume, database size and free space before choosing a maintenance window; this
runbook does not assert the current state of a host. The dated [release rehearsal](../history/scientific-workbench-rollout.md)
and [replacement plan](../history/m1-replacement-deployment.md) are historical evidence.

## Compose topology

Production has six default services: `db`, `backend`, `worker`, `response-runtime`,
`frontend` and `nginx`. The optional `exports` profile adds `export-worker`, whose
image and runtime requirements are described in the [export contract](../contracts/report-export.md).
Starting that profile does not make the reports capability available.

`response-runtime` runs `python -m app.workers.response_runtime`: a watchdog plus a
supervisor that claims response jobs and runs each attempt in a contained child.
It requires Linux pidfd support; see [response runtime](response-runtime.md).
`make ci-compose` verifies the shared backend image, restart policy, storage mounts
and database connection budget across the development and production overlays.

Two rules govern where storage is mounted.

**Device identity.** Retained capacity is bound to the `st_dev` of the upload root as
the process that applied the capacity plan saw it. `backend/app/services/retained_storage.py`
refuses with `retained_capacity_volume_mismatch` when a caller's root reports a
different device. Every process that writes retained evidence — API, ingestion worker,
response runtime, and the one-off operator containers — must therefore see the same
device at `/app/storage/uploads`. A macOS-native process cannot share a capacity row
with Linux containers; run those writers in containers sharing the same mount.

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

If upgrading a host that still uses `/srv/fermplot/uploads`, move it to
`/srv/fermplot/storage/uploads`. Do this in the drained window, after the final backup
and before starting the new images, so nothing writes to the directory while it moves. On the box:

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

## Drained maintenance window

1. Review the exact source and migration chain from the deployed stamp to the target
   head. Run `make ci` and `make ci-scale` on that source, rehearse against a restored
   populated backup, and record migration time, lock waits, peak database/WAL size,
   free space and combined resident memory. Policy ceilings are not measured capacity.
   Whole-table rewrites need the headroom described in [deployment](deploy-production.md#schema-changes-on-beta).
2. Publish pinned images and retain the old image, compose configuration and verified
   backup. Block external traffic and stop every writer: `backend`, `worker`,
   `response-runtime`, any active `export-worker` and operator commands. Leave `db`
   available, confirm no old transaction or worker attempt remains, and take the final
   coherent database/file backup after draining.
3. Complete any storage-parent move before starting one-off containers. Use the pinned
   backend image, owner `MIGRATION_DATABASE_URL`, and an entrypoint override that runs
   only migrations. Check `statement_timeout` and `lock_timeout`; stage expensive
   revisions at reviewed commit boundaries. Finish with `alembic current` and
   `alembic check`. Never stamp or hand-edit migration history. The historical
   [canonical-unit procedure](scientific-data-rollout-20260905.md) records the one-off
   command shapes and reviewed adoption ordering for upgrades crossing that boundary.
4. Measure, review and apply [retained storage](retained-storage.md) from a container
   sharing `/app/storage`. Include database, WAL, backup and retained-input growth in
   the free-space floor. Register and activate only a scientist-reviewed
   [pilot catalogue](pilot-catalogue.md); a synthetic reviewer string is not approval.
   Inventory historical evidence with [scientific readiness](scientific-readiness.md)
   and apply only reviewed batches while source jobs remain drained.
5. Restart the services with explicitly reviewed [capability flags](workbench-capabilities.md).
   Only planning and responses are implemented capability gates. Keep responses off
   until catalogue approval, retained-storage allowance, browser/pilot acceptance and
   applicable restore evidence are recorded for the target deployment. Artifact,
   report, agent-access and screening flags cannot be enabled in this build.
6. Run the deployment health checks, verify the schema stamp and session capability
   projection, and exercise the enabled workflow through the browser. For responses,
   verify a small recompute reaches terminal success and the prepared matrix, preview,
   summary, completion snapshot and study export agree. Commands need their documented
   idempotency key and version precondition; preview and query reads do not.

## Capacity and recovery

Each response attempt reserves `RESPONSE_MAX_RETAINED_BYTES` up front (default 2 GiB).
Two active attempts per workspace require 4 GiB of allowance at that default. A lower
allowance fails jobs with `storage_refused`; correcting it requires an explicit new
recompute, not an automatic retry. Review both the per-workspace allowance and the
shared volume floor. Job and preview address-space caps are 512 MiB and 1 GiB;
measure simultaneous resident memory on the target host before selecting concurrency.
Use `make ci-compose` for the current connection-budget calculation rather than a
copied total, and include the optional export worker when it is deployed.

Retained files must be durable before their database references. Back up and restore
the database and files from one coherent epoch: extra unreferenced files are safe,
but a database restored ahead of its required files is not recoverable. Run
`make ci-retained-restore` for isolated Linux restore/replay evidence and a separate
durable-server disaster recovery drill before treating a deployment as recoverable.
The synthetic tmpfs rehearsal does not prove block-storage durability, production
volume, whole-chain migration time or deadline behavior.

Do not downgrade across the frozen migration boundary. Keep writers stopped after a
partial migration, inspect the actual committed stamp and retained logs, and assess
retry against the rehearsed stages. Recovery across an incompatible schema change
uses the verified coherent backup and matching old image in an isolated or replacement
database, with counts and health checks before traffic reopens.
