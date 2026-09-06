# Retained storage capacity, backup and restore

Three private operator commands configure and protect the retained scientific volume that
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
  fit the measured headroom. Other allowances are reported for review; nothing shares
  the volume automatically.

If the database or backups live on the retained filesystem, their peak and growth
belong in the chosen floor. Used bytes are already excluded from available bytes and
must not be subtracted again.

## Apply

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --apply /private/plan.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Reviewed measurement"'
```

Apply takes the whole-volume file exclusion before any database work, then locks the
capacity and budget rows and re-reads the reservation and blob sums. It refuses when:

- the plan digest, database, canonical root or any reviewed sum differs;
- the root is on another device than the plan, or an existing capacity row is bound to
  another device than the root, even when the plan was generated from that very state;
- a capacity row is absent while any reservation, blob, manifest or budget exists, or a
  budget row is absent while the workspace holds retained evidence: ordinary first
  configuration never adopts existing evidence, only the fresh-target restore may;
- persisted capacity or budget counters disagree with the ledger sums;
- the current available bytes no longer support the reviewed floor and allowance, or an
  allowance falls below the workspace's committed bytes.

It never shrinks a reviewed value, releases or relabels a reservation, or changes an
established device. First configuration inserts the capacity row with the measured
device and the exact outstanding reserve (proven zero on an ordinary first deployment)
and the budget row with the exact ledger sums; existing rows on the same device take the
new floor, allowance and measurement digest. Two strict audit events (`retained_storage`,
target `capacity:1` globally and `budget:<workspace>` in the workspace) are staged last
and commit with the rows. Re-running an applied plan reports the committed result without
writing.

## Backup bundle

```sh
make retained-backup BACKUP_ARGS='--output /private/bundle-new --window-seconds 3600'
```

Drain new scientific writers first; the command records reservations in every state but
releases none. It takes the whole-volume file exclusion, opens one read-only
repeatable-read transaction, exports that snapshot and passes it to a custom-format
`pg_dump`, so the dump and the file copies describe the same instant. One wall-clock
window bounds everything: the SQL budget, every file block copied or hashed, the
inventory, the dump process and the final publication. A dump that outlives the window
is terminated and waited for, and when Docker owns it the named tool container is stopped;
the failure message records what was observed and no completion manifest is written.

Before anything is materialised the snapshot is admitted against explicit bounds: at
most 100,000 files (blobs, pins and up to three files per upload), 1,000 budget rows, and a
catalogue of at most 20,000 rows or 64 MiB. Every blob and manifest-pinned source is
required: a missing or digest-mismatched file fails the bundle. Uploaded originals, source
markers and synthetic truth files that no manifest pins are copied when present and listed
under `unavailable_unpinned` otherwise. Files are copied in 64 KiB blocks, hashed while
copying, fsynced, and listed one per line in `files.jsonl` as they complete. Before the
atomic rename every directory in the staging tree is fsynced, the dump is fsynced once more
(PostgreSQL 16 already fsyncs its custom archive), and `backup.json` is written last with
the source address and root, admitted counts, schema and catalogue identity, full capacity
record, budgets and reservation sums, and the dump and inventory digests.

The backend image has no PostgreSQL client. Where the operator runs in Docker, pass
`--docker-image postgres:16-alpine --docker-network <compose network> --docker-dbname
<the same database as the container reaches it>`; the tool refuses a translated address
that names a different database or role, names its container so it can be stopped, and
passes the password only through `PGPASSWORD`.

## Fresh-target restore

Restore targets the disposable test database named by `TEST_DATABASE_URL` and
`TEST_MIGRATION_DATABASE_URL`; the existing test-database guards refuse product,
development and demo targets. The destination root must be a new or empty directory and
may be the same in-container path the source used, because the approved Linux lane mounts
a different fresh volume there so legacy absolute paths stay valid. Isolation is proven by
the newly created database, the empty root and the recorded device provenance, not by
path text.

Measure the empty destination first:

```sh
make retained-restore RESTORE_ARGS='--bundle /private/bundle --destination-root /app/storage/uploads --measure-destination --output /private/restore-measurement'
```

`destination-measurement.json` records the backup identity and digest, the original
capacity record, source and destination addresses, the destination `st_dev` and available
bytes, and the reserve every restored reservation still holds. `binding-template.json`
leaves `minimum_free_bytes` and `rationale` `null`; the operator fills them and reviews the
digest. A bundle whose source had no capacity row has nothing to bind and is restored
without a plan.

```sh
make retained-restore RESTORE_ARGS='--bundle /private/bundle --destination-root /app/storage/uploads --binding /private/binding.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Isolated restore proof" --window-seconds 3600'
```

The restore re-verifies the bundle's manifest, dump and inventory digests, requires a
binding plan exactly when the source had a capacity row, and checks that plan against the
bundle, the destination address, root and device before creating anything. It derives a
`pg_restore` list from the dump's table of contents omitting exactly the `TABLE DATA
public.retained_storage_capacity` entry (zero or several refuse) and restores every other
entry in one transaction with `--exit-on-error`, triggers enabled and `alembic_version`
untouched, under the same one wall-clock window as the file copy.

Inventory keys are confined to both the bundle and the destination root: absolute or
traversing keys, symlinks and repeated keys refuse, and the inventory must hold exactly the
count the manifest recorded. The restored schema revision, catalogue epoch and
fingerprint, graph counts, reservation sums and budgets must equal the source snapshot,
every referenced blob and pin must exist at the destination, and the destination must have
no capacity row. Only then is the destination bound by a first insert whose reserve is the
exact restored sum and whose measurement digest is the reviewed binding plan's own digest,
never the source measurement's; the destination's current headroom under the reviewed
floor must preserve that reserve. One strict `retained_storage` audit event records the
first-binding fact, backup and plan digests, source and destination addresses, roots and
devices, and whether the devices differ. Workspace allowances, graph rows and published
transaction identities are unchanged. A restore whose devices match is recorded as such
and does not prove the distinct-device branch.
