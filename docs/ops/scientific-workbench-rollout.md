# Scientific workbench rollout

Use this guide with [production deployment](deploy-production.md) for a workbench
schema or topology change. Before choosing a maintenance window, record the deployed
image, schema revision, mounted volume, database size and free space. Check these
details on the target host.

## Compose topology

Production has five services: `db`, `backend`, `worker`, `frontend` and `nginx`.

The `worker` service runs `python -m app.workers`. The worker handles ingestion.
Its threads claim response jobs, jobs that save artifact outputs and previews one
at a time. Its reaper recovers lost attempts. See
[Response, preview and artifact jobs in the worker](response-runtime.md).

The `make ci-compose` target verifies the shared backend image, restart policy,
storage mounts and database connection budget across the development and
production overlays.

Two rules govern where the services mount storage.

**Device identity.** The process that applies the capacity plan binds retained
capacity to the upload root's `st_dev` as that process sees it. The code in
`backend/app/services/retained_storage.py` refuses with
`retained_capacity_volume_mismatch` when a caller's root reports a different device.
The API, worker and one-off operator containers must see the same device at
`/app/storage/uploads` when they write retained evidence. A macOS-native process
cannot share a capacity row with Linux containers. Run those writers in
containers that share the same mount.

**Shared parent.** The file lock prevents source replacement or volume reset from
overlapping writes of retained evidence. The lock lives outside `uploads`.
The `retained_file_exclusion` function
in `backend/app/services/retained_storage.py` puts its lock directory at
`root.parent / ".fermplot-evidence-locks-<sha256 of root>"`. This path is under
`/app/storage`, outside `/app/storage/uploads`.

Mounting only `uploads` gives
different containers different locks. See [Retained storage](retained-storage.md).

All three services mount the storage **parent**. In production they mount
`${FERMPLOT_DATA_ROOT:-/srv/fermplot}/storage` at `/app/storage`. Elsewhere they
mount the `fermplot_storage` named volume. The `UPLOAD_STORAGE_DIR` setting stays
at `/app/storage/uploads`.

### Host directory move

If you are upgrading a host that still uses `/srv/fermplot/uploads`, move it to
`/srv/fermplot/storage/uploads`. Do this in the drained window after the final
backup and before starting the new images. This order keeps writers out during
the move. Run these commands on the box.

```bash
sudo mkdir -p /srv/fermplot/storage
sudo mv /srv/fermplot/uploads /srv/fermplot/storage/uploads
sudo chown 999:999 /srv/fermplot/storage /srv/fermplot/storage/uploads
ls -ln /srv/fermplot /srv/fermplot/storage
```

In the backend image, `999:999` is `appuser:appgroup`. The parent directory needs
that owner and group too. The first container to write retained evidence creates
the lock directory inside `/app/storage`. A container cannot change the owner of
its own mount.

Within one filesystem, `mv` renames the directory. It copies no bytes and preserves
the inode and the upload root's `st_dev`. An existing retained capacity row stays
valid. Nothing recreates `/srv/fermplot/uploads`. If the old directory is still
there, the move was a copy. The two copies diverge.

Compose creates a missing bind source. If you skip the move, Compose starts with
an empty `/srv/fermplot/storage` that root owns. Every upload fails with `EACCES`
and the old directory stays where it was. Confirm the listing above before
starting the stack.

## Drained maintenance window

Policy ceilings do not measure capacity. Whole-table rewrites need the headroom
in [deployment](deploy-production.md#schema-changes).

1. Review the exact source and migration chain from the deployed revision to the target head.

2. Run `make ci` on that source.

3. Run `make ci-scale` on that source.

4. Rehearse against a restored populated backup.

5. Record migration time, lock waits, peak database and WAL size, free space and combined resident memory.

6. Publish pinned images.

7. Retain the old image, Compose configuration and verified backup.

8. Block external traffic.

9. Stop every writer, including `backend`, `worker` and operator commands.

10. Leave `db` available.

11. Confirm no old transaction or worker attempt remains.

12. Send the pre-migration database dump to S3 after draining.

13. Take a release snapshot before storage changes.

See [Data-volume snapshots and recovery](data-volume-recovery.md).

14. Complete any storage-parent move before starting one-off containers.

15. Use the pinned backend image with the owner `MIGRATION_DATABASE_URL` and a migration-only entrypoint override.

16. Check `statement_timeout` and `lock_timeout`.

17. Stage expensive revisions at reviewed commit boundaries.

18. Finish by running `alembic current`.

19. Run `alembic check`.

Never set the migration revision directly or edit migration history by hand. For
upgrades crossing the canonical-unit boundary, the historical
[canonical-unit procedure](scientific-data-rollout-20260905.md) records suitable
one-off commands and the reviewed adoption order.

20. Measure [retained storage](retained-storage.md) from a container that shares `/app/storage`.

21. Include database, WAL, backup and retained-input growth in the free-space floor.

22. Review the retained storage plan.

23. Apply the plan from a container that shares the same storage parent.

24. Register only a scientist-reviewed [pilot catalog](pilot-catalogue.md).

25. Activate only a scientist-reviewed pilot catalog.

A synthetic reviewer string does not give approval.

26. Inventory historical evidence with [scientific readiness](scientific-readiness.md).

27. Apply only reviewed batches while source jobs remain drained.

28. Restart the services with explicitly reviewed [capability flags](workbench-capabilities.md).

The response workflow refuses uploads and recomputes until an operator applies
a retained-storage allowance and a pilot catalog plan is active on the target
deployment.

29. Run the deployment health checks.

30. Verify the schema revision.

31. Verify the session capability projection.

32. Exercise the enabled workflow through the browser.

33. For responses, verify that a small recompute reaches terminal success.

34. Check that the prepared matrix, preview, summary, completion snapshot and experiment export agree for that recompute.

Commands need their documented idempotency key and version precondition.
Preview and query reads do not.

## Capacity and recovery

Before its first chunk, each response attempt reserves the bytes its snapshot
calculates (`docs/contracts/retained-scientific-inputs.md`). The reservation has
a ceiling of `RESPONSE_MAX_RETAINED_BYTES` (default 2 GiB). Two active attempts
per workspace need at most 4 GiB of allowance at that default. A lower allowance
fails jobs with `storage_refused`. To recover, start an explicit new recompute.
The job does not retry automatically.

Review both the per-workspace allowance and the shared volume floor. Jobs and
previews run in the worker process under its memory limit. Measure the worker's
resident memory on the target host before selecting concurrency. Use
`make ci-compose` for the current connection budget calculation. Do not use
a copied total.

Writers must make retained files durable before writing their database references.
A recovered database needs every file it references. Alpha sends nightly
and pre-migration PostgreSQL dumps to S3. Alpha rehearses restoring those dumps
with `scripts/ops/pg-restore-rehearsal.sh`.

Before admitting the first real user, enable snapshots of the data volume that
holds PostgreSQL and the stored files together. Keep a separately administered
copy. Rehearse restoring the volume and replaying a retained result on an isolated
host. See [Data-volume snapshots and recovery](data-volume-recovery.md).

Do not downgrade across the frozen migration boundary. Keep writers stopped after
a partial migration. Inspect the actual committed revision and retained logs.
Assess a retry against the rehearsed stages. To recover across an incompatible
schema change, use the verified recovery copy and matching old image in an
isolated or replacement environment. Verify counts and health before reopening
traffic.
