# Retained storage capacity

Four private operator commands configure and protect the retained scientific volume that
`docs/contracts/retained-scientific-inputs.md` requires before any retained scalar write.
Each command needs explicit database and root configuration. None defaults to the
application database, seeds data on its own or activates a capability. A synthetic
fixture measurement proves the software. It does not set production capacity.

## Measure

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --output /private/retained-new'
```

Read-only measurement is the default. The command needs `MIGRATION_DATABASE_URL`
and an absolute `UPLOAD_STORAGE_DIR`. It uses a read-only repeatable-read snapshot
under one 60-second wall deadline. It publishes a new private directory only after
the whole observation succeeds.

The `measurement.json` file contains:

- The platform and kernel, canonical root, `st_dev`, filesystem and available bytes.
- The database identity and schema revision, and the existing capacity and budget
  rows or their absence.
- Reservation sums for every state, with a separate total for the active charge.
- Blob, manifest, chunk, pin and upload totals for the volume and workspace.
- Other workspaces' allowances (at most 1,000).
- Bytes under the chunk tree that no blob row claims. The command checks files
  against the accounting records in batches of 500, up to 200,000 files.

The `plan-template.json` file contains a plan with that state and its measurement
digest. The `minimum_free_bytes`, `retained_limit_bytes` and `rationale` fields are
`null` until the operator fills them. All byte values are exact integers.

Reservation sums count every state because the frozen accounting triggers count
every state. The command refuses the whole measurement if the chunk tree or
budget population exceeds the bounds or the deadline passes. It publishes no
partial measurement.

The command reports arithmetic. The operator sets policy.

- volume headroom for new reservations = available bytes − floor − outstanding reserve;
- workspace committed = accounted blob bytes + scalar reserve;
- the allowance must be at least the committed bytes, and its additional allowance must
  fit the measured headroom.

The command reports other allowances for review. Only the default allowance below
requires no plan.

If the database or backups live on the retained filesystem, include their peak
and growth in the chosen floor. Available bytes already exclude used bytes.
You must not subtract used bytes again.

## Apply

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --apply /private/plan.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Reviewed measurement"'
```

`PLAN_DIGEST` is the digest of the parsed plan. Calculate it with
`document_digest(RetainedStoragePlan.model_validate_json(text))` from
`app.services.retained_storage_operations`. The file's sha256 is a different digest.
No command prints the plan digest.

Apply takes the whole-volume file lock before any database work. It then locks the
capacity and budget rows and reads the reservation and blob sums again. It refuses
in these cases.

- The plan digest, database, canonical root or any reviewed sum differs.
- The root is on a different device from the plan, or an existing capacity row
  refers to a different device from the root. Apply refuses even if the operator
  generated the plan from that same state.
- A capacity row is absent while any reservation, blob, manifest or budget exists.
- A budget row is absent while the workspace holds retained evidence.
- The stored capacity or budget counters disagree with the sums in the accounting records.
- The current available bytes no longer support the reviewed floor and allowance.
- An allowance falls below the workspace's committed bytes.

Apply never shrinks a reviewed value, releases or relabels a reservation, or
changes an established device. On first configuration, apply inserts the capacity
row with the measured device and zero outstanding reserve. It inserts the budget
row with the exact sums from the accounting records. For existing rows on the
same device, apply saves the new floor, allowance and measurement digest.

Apply stages two strict audit events (`retained_storage`, target `capacity:1`
globally and `budget:<workspace>` in the workspace) last. It commits the events
with the rows. Rerunning an applied plan reports the committed result without
writing.

## Default allowance at approval

`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` sets the allowance for the new
workspace when an operator approves an access request. It takes a positive integer
and is unset by default. Approval inserts the workspace's budget row with the
configured limit and zero accounted and reserved bytes. The measurement digest
names the setting and its value. In the same transaction, approval stages a strict
`retained_storage` audit event for `budget:<workspace>`.

Approval writes no budget or audit event if the setting is unset or the capacity
row does not exist yet. A budget therefore never precedes the first capacity apply.
Approval does not measure the volume. Each reservation still checks the volume's
floor and outstanding reserve at admission.

An operator measures and applies a plan for this workspace the same way as for
other workspaces. The operator reviews the allowance row as the existing budget
and can raise or replace the allowance. Alpha sets
`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592` (8 GiB), enough for four
attempts at the 2 GiB scalar reservation ceiling. A scalar attempt reserves the
size its snapshot calculates, so small attempts hold far less.

## Reconcile storage reservations

```sh
make retained-reconcile
make retained-reconcile RECONCILE_ARGS='--apply'
```

An upload and a corpus-loader entry each hold an `upload` reservation while they
write. The writer releases the reservation after its transaction commits (publish)
or after it removes its files (abandon). If release fails, the writer logs
`... reservation <id> requires reconciliation` with the cause. The reservation
stays `active` and charges its full ceiling against volume headroom until
reconciliation settles it.

The worker (`python -m app.workers`) owns storage reservations. It runs the same
reconciliation as `--apply` every `RESERVATION_SWEEP_INTERVAL_SECONDS` (default
3600). It uses `RESERVATION_SWEEP_AGE_HOURS` (default 24, minimum 1) for
`--older-than-hours`. It logs each reservation it published or abandoned and
each one that needs an operator. The command runs the same reconciliation on
demand. Once you fix the cause of a `needs_operator` reservation, use the command
to settle it.

The command needs `MIGRATION_DATABASE_URL` and an absolute `UPLOAD_STORAGE_DIR`.
It reads the oldest 1,000 active upload reservations and the oldest 1,000 active
scalar reservations created more than `--older-than-hours` ago. The default age
is 24 hours and the minimum is 1 hour, so the command leaves any writer still
open alone. Run it again to continue past 1,000.

The command prints one JSON report with a count for each outcome. It gives each
reservation's purpose, id, workspace, request id, ceiling, age and outcome.
The default dry run writes nothing. The `--apply` option performs the releases.

The command traces each upload reservation through the ID the writer used to
reserve it.

- `published` means the reservation's workspace has an uploaded-file row with that
  ID and every file it names is on the volume. Release runs the writer's own
  finish operation. That operation rechecks durability, device and the byte ceiling.
- `abandoned` means no such row exists and the writer owns everything it left.
  The files consist of regular files directly inside the `<id>` source directory
  and `<id>_*` staging files at the root. An upload uses the same ID for its
  source and, therefore, its durable directory. The `removed_paths` field lists
  those files and the directory relative to the root.
- `needs_operator` includes a `reason` from the list below. The command deletes
  nothing and the reservation keeps its charge.

To abandon an upload reservation with `--apply`, the command takes the exclusive
volume lock before it deletes the listed files and directory. A running writer
makes it refuse with `retained_storage_busy`. Before deletion, the command rechecks
that no uploaded-file row has the ID or names any of the paths. This includes
relative paths and absolute paths under any mount point. It also rechecks that
no source has the ID.

After deletion, the writer's own abandon operation rechecks that every path is
gone. This includes any path that a failed cleanup recorded on the reservation
(`upload_cleanup_failures`).

- `writer_files_present` means something there does not clearly belong to the writer.
  Examples include a dotfile such as the corpus loader's `.fermplot-source.json`,
  a symlink, or a nested directory. A recorded failed-cleanup path outside the
  writer's paths also gives this reason.
- `retained_cleanup_referenced` means a row or source owns the files.
- `retained_file_missing` means the row names a file that does not exist.
- A refusal from removal, finish or abandon supplies its own code.

A corpus-loader entry reserves with its source ID, so `<id>` is its source
directory. The loader writes its `.fermplot-source.json` marker first. A corpus
entry therefore always gets `writer_files_present`. The reservation does not
record which files it admitted. The command cannot prove that the entry published,
so it lists the reservation. For any other `writer_files_present`, remove the
files no uploaded-file row references and run the command again.

### Scalar reservations

A response job's claim holds a `scalar` reservation while it prepares chunks.
Each new chunk moves its bytes from reserved to accounted when its blob row
commits. When the claim fails, the job body returns the unwritten reserve at
once unless it installed a new chunk's file without committing its row.

That reservation stays `active` until the worker's periodic reconciliation or
this command settles it. So does every reservation whose worker ended before
the job body returned. This includes exit code 70 at an overrun wall deadline,
a kill, or a memory-limit kill. The request ID identifies the response job.
The attempt ID is the claim's lease token.

The command reports `abandoned` when all three conditions hold.

- The job no longer holds the claim with the reservation's lease token.
- The claim ended more than `--older-than-hours` ago, by the job's finish time,
  its later claim or its requeue.
- The reservation is still active, so the claim did not publish with it.

The `removed_paths` field lists files under `.scientific-inputs/<workspace>/`
that no blob row names and that the writer wrote before its claim ended.
An interrupted install leaves these chunk files or `.pending-*` temporary files.

With `--apply`, the command takes the exclusive volume lock before deleting
those files. A live writer makes it refuse with `retained_storage_busy` after a
short bounded wait. The command rechecks that no blob or manifest source names
the files before deleting them. It then returns the remaining reserve.
Bytes of blobs the claim committed stay accounted.

The command reports `needs_operator` with a `reason` in these cases.

- `attempt_unreleased` means the job still runs under that lease token.
- `attempt_recently_released` means the claim ended too recently.
- `attempt_missing` means no response job in the workspace has the request ID.
- `writer_files_present` means the workspace's chunk tree contains something
  other than a chunk file or pending temporary file.
- A refusal from removal or release supplies its own code.

Alpha sends nightly and pre-migration database dumps to S3. Before admitting the
first real user, enable snapshots of the data volume that holds PostgreSQL and
retained files together, with a separately administered copy. See
[Data-volume snapshots and recovery](data-volume-recovery.md).
