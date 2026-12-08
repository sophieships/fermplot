# Retained storage capacity

Four private operator commands configure and protect the retained scientific volume that
`docs/contracts/retained-scientific-inputs.md` requires before any retained scalar write.
Each needs explicit database and root configuration, never defaults to the application
database, seeds nothing on its own and activates no capability. A synthetic fixture
measurement proves the software; it is not a production capacity decision.

## Measure

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --output /private/retained-new'
```

Read-only measurement is the default. It needs `MIGRATION_DATABASE_URL` and an absolute
`UPLOAD_STORAGE_DIR`, runs in a read-only repeatable-read snapshot under one 60-second
wall deadline, and publishes a new private directory only after the whole observation
succeeds:

- `measurement.json` — platform and kernel, canonical root, `st_dev`, filesystem and
  available bytes, database identity and schema revision, the existing capacity and
  budget rows or their absence, reservation sums for every state with the active charge
  broken out, blob/manifest/chunk/pin/upload totals for the volume and the workspace,
  other workspaces' allowances (at most 1,000), and bytes under the chunk tree that no
  blob row claims (walked in batches of 500 against the ledger, at most 200,000 files).
- `plan-template.json` — the plan pre-filled with that state and its measurement
  digest. `minimum_free_bytes`, `retained_limit_bytes` and `rationale` are `null` until
  the operator fills them. All byte values are exact integers.

Reservation sums count every state, because the frozen accounting triggers do; a chunk
tree or budget population beyond the bounds, or a passed deadline, refuses the whole
measurement rather than publishing a partial one.

The command reports arithmetic, not policy:

- volume headroom for new reservations = available bytes − floor − outstanding reserve;
- workspace committed = accounted blob bytes + scalar reserve;
- the allowance must be at least the committed bytes and its additional allowance must
  fit the measured headroom. Other allowances are reported for review; only the default
  allowance below is granted without a plan.

If the database or backups live on the retained filesystem, their peak and growth
belong in the chosen floor. Used bytes are already excluded from available bytes and
must not be subtracted again.

## Apply

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --apply /private/plan.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Reviewed measurement"'
```

`PLAN_DIGEST` is the digest of the parsed plan, not the file's sha256:
`document_digest(RetainedStoragePlan.model_validate_json(text))` from
`app.services.retained_storage_operations`. No command prints it.

Apply takes the whole-volume file exclusion before any database work, then locks the
capacity and budget rows and re-reads the reservation and blob sums. It refuses when:

- the plan digest, database, canonical root or any reviewed sum differs;
- the root is on another device than the plan, or an existing capacity row is bound to
  another device than the root, even when the plan was generated from that very state;
- a capacity row is absent while any reservation, blob, manifest or budget exists, or a
  budget row is absent while the workspace holds retained evidence;
- persisted capacity or budget counters disagree with the ledger sums;
- the current available bytes no longer support the reviewed floor and allowance, or an
  allowance falls below the workspace's committed bytes.

It never shrinks a reviewed value, releases or relabels a reservation, or changes an
established device. First configuration inserts the capacity row with the measured
device and zero outstanding reserve
and the budget row with the exact ledger sums; existing rows on the same device take the
new floor, allowance and measurement digest. Two strict audit events (`retained_storage`,
target `capacity:1` globally and `budget:<workspace>` in the workspace) are staged last
and commit with the rows. Re-running an applied plan reports the committed result without
writing.

## Default allowance at approval

`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` (a positive integer, unset by default) is
the allowance approving an access request gives the new workspace. Approval inserts that
workspace's budget row with the configured limit, zero accounted and reserved bytes and a
measurement digest that names the setting and value, and stages a strict `retained_storage`
audit event for `budget:<workspace>` in the same transaction. It writes nothing when the
setting is unset or the capacity row does not exist yet, so a budget never precedes the
first capacity apply. No volume measurement is taken: every reservation still checks the
volume's floor and outstanding reserve at admission.

An operator plan for such a workspace measures and applies like any other; it reviews the
granted row as the existing budget and can raise or replace the allowance. Alpha sets
`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592` (8 GiB): four attempts at the
2 GiB scalar reservation ceiling. A scalar attempt reserves what its snapshot sizes, so
small attempts hold far less.

## Reconcile storage reservations

```sh
make retained-reconcile
make retained-reconcile RECONCILE_ARGS='--apply'
```

An upload and a corpus-loader entry each hold an `upload`
reservation while they write, and release it after their transaction commits (publish)
or after their files are removed (abandon). When that release itself fails, the writer
logs `... reservation <id> requires reconciliation` with the cause, and the reservation
stays `active`, charging its full ceiling against volume headroom until it is settled.

The worker (`python -m app.workers`) owns storage reservations. Every
`RESERVATION_SWEEP_INTERVAL_SECONDS` (default 3600) it runs the same reconcile as
`--apply`, with `--older-than-hours` taken from `RESERVATION_SWEEP_AGE_HOURS` (default
24, minimum 1), and logs each reservation it published or abandoned and each one that
needs an operator. The command below does the same on demand and is how an operator
settles a `needs_operator` reservation once its cause is fixed.

It needs `MIGRATION_DATABASE_URL` and an absolute `UPLOAD_STORAGE_DIR`, reads the oldest
1,000 active upload reservations and the oldest 1,000 active scalar reservations created more than `--older-than-hours` ago (default 24,
minimum 1, so a writer still open is never touched), and prints one JSON report with a
count per outcome and every reservation's purpose, id, workspace, request id, ceiling,
age and outcome. The default is a dry run that writes nothing; `--apply` performs the releases.
Run it again to continue past 1,000.

Each upload reservation is traced through the id it reserved with:

- `published`: an uploaded-file row with that id exists in the reservation's workspace
  and every file it names is on the volume. The release runs the writer's own finish,
  which re-checks durability, device and the byte ceiling.
- `abandoned`: no such row exists, and everything the writer left is its own:
  regular files directly inside the `<id>` source directory (an upload names its data
  source, and so its durable directory, with the same id), and `<id>_*` staging
  files at the root. `removed_paths` lists those files and the directory, relative to the root. With `--apply` they are deleted first, holding the
  volume lock exclusively (a writer still running makes this refuse with
  `retained_storage_busy`) and after re-checking that no uploaded-file row has the id or names
  any of the paths (relative, or absolute under any mount point) and no data source has
  the id; then the writer's own abandon re-checks that every path, and any path a
  failed cleanup recorded on the reservation (`upload_cleanup_failures`), is gone.
- `needs_operator`, with a `reason`: `writer_files_present` (something there is not
  plainly the writer's: a dotfile such as the corpus loader's `.fermplot-source.json`,
  a symlink, a nested directory, or a recorded failed-cleanup path outside those paths),
  `retained_cleanup_referenced` (a row or data source owns the files),
  `retained_file_missing` (the row exists but a file it names does not), or the refusal
  code from the removal, finish or abandon. Nothing is deleted and the reservation
  keeps its charge.

A corpus-loader entry reserves with its source id, so `<id>` is its source directory,
and the loader writes its `.fermplot-source.json` marker first. A corpus entry is
therefore always `writer_files_present`: the reservation does not record which of the
directory's files it admitted, so the command cannot prove the publish and lists it
instead. For any other `writer_files_present`, remove the files no uploaded-file row
references and run the command again.

### Scalar reservations

A response job's claim holds a `scalar` reservation while it prepares chunks. Each new
chunk moves its bytes from reserved to accounted when its blob row commits. When the claim
fails, its job body returns the unwritten reserve at once, unless a new chunk's file was
installed and its row did not commit. That reservation, and every reservation of a claim
whose worker ended before the job body returned (exit code 70 at an overrun wall
deadline, a kill, a memory-limit kill), stays `active` until the sweep or this command
settles it. The request id is the response job and the attempt id is the claim's lease
token.

- `abandoned`: the job no longer holds the claim with the reservation's lease token,
  and its claim ended more than `--older-than-hours` ago (by the job's finish time, its
  later claim or its requeue), and the reservation is still active, so the claim did not
  publish with it. `removed_paths` lists the files under
  `.scientific-inputs/<workspace>/` that no blob row names and that were written before
  the claim ended: chunk files an interrupted install left and `.pending-*`
  temporaries. With `--apply` they are deleted holding the volume lock exclusively
  (a live writer makes this refuse with `retained_storage_busy` after a short bounded
  wait) after re-checking that no blob or manifest source names them, and then the
  remaining reserve returns. Bytes of blobs the claim committed stay accounted.
- `needs_operator`, with a `reason`: `attempt_unreleased` (the job still runs under that
  lease token), `attempt_recently_released`, `attempt_missing` (no response job with the
  request id in the workspace), `writer_files_present`
  (something in the workspace's chunk tree is not a chunk file or pending temporary),
  or the refusal code from the removal or release.

Alpha sends nightly and pre-migration database dumps to S3. Before admitting the
first real user, enable snapshots of the data volume that holds PostgreSQL and
retained files together, with a separately administered copy. See
[Data-volume snapshots and recovery](data-volume-recovery.md).
