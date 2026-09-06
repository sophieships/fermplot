# Retained storage capacity and allowances

`make retained-storage` configures the measured admission that
`docs/contracts/retained-scientific-inputs.md` requires before any retained scalar
write: the singleton volume floor in `retained_storage_capacity` and one workspace's
allowance in `scientific_storage_budgets`. It is a private operator command. It needs
`MIGRATION_DATABASE_URL` and an absolute `UPLOAD_STORAGE_DIR`, never defaults to the
application database, and seeds nothing on its own. A synthetic fixture measurement
proves the software; it is not a production capacity decision.

## Measure

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --output /private/retained-new'
```

Read-only measurement is the default. It runs in a read-only repeatable-read snapshot
and publishes a new private directory only after the whole observation succeeds:

- `measurement.json` — platform and kernel, canonical root, `st_dev`, filesystem and
  available bytes, database identity and schema revision, the existing capacity and
  budget rows or their absence, reservation sums with active remaining bytes separate
  from published and abandoned counts, blob/manifest/chunk/pin/upload totals for the
  volume and the workspace, other workspaces' allowances, and bytes under the chunk
  tree that no blob row claims.
- `plan-template.json` — the plan pre-filled with that state and its measurement
  digest. `minimum_free_bytes`, `retained_limit_bytes` and `rationale` are `null` until
  the operator fills them. All byte values are exact integers.

The command reports arithmetic, not policy:

- volume headroom for new reservations = available bytes − floor − outstanding reserve;
- workspace committed = accounted blob bytes + active scalar reserve;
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
capacity and budget rows and re-reads the reservation and blob sums. It refuses when the
plan digest, database, canonical root, device or any reviewed sum differs, when the
current available bytes no longer support the reviewed floor and allowance, or when an
allowance falls below the workspace's committed bytes. It never shrinks a reviewed value,
releases or relabels a reservation, or changes an established device: a moved volume is
bound only through the fresh-target restore path.

First configuration inserts the capacity row with the measured device and the exact
outstanding reserve, and the budget row with the exact ledger sums; for an ordinary first
deployment those sums are proven zero. Existing rows on the same device take the new floor,
allowance and measurement digest. Two strict audit events (`retained_storage`, target
`capacity:1` globally and `budget:<workspace>` in the workspace) are staged last and commit
with the rows. Re-running an applied plan reports the committed result without writing.

## Backup bundle

```sh
make retained-backup BACKUP_ARGS='--output /private/bundle-new'
```

Drain new scientific writers first; the command records active reservations but does not
release them. It takes the whole-volume file exclusion, opens one read-only repeatable-read
transaction, exports that snapshot and passes it to a custom-format `pg_dump`, so the dump
and the file copies describe the same instant. Every blob and manifest-pinned source is
required: a missing or digest-mismatched file fails the bundle. Uploaded originals, source
markers and synthetic truth files that no manifest pins are copied when present and listed
under `unavailable_unpinned` otherwise. Files are copied in bounded blocks, hashed while
copying, fsynced, and listed one per line in `files.jsonl`. `backup.json` is written last
and the staging directory is renamed into place only after the dump exits zero, so a
partial bundle never carries a completion manifest.

The backend image has no PostgreSQL client. Where the operator runs in Docker, pass
`--docker-image postgres:16-alpine --docker-network <compose network> --docker-dbname
<the same database as the container reaches it>`; the tool refuses a translated address
that names a different database or role, and the password travels only through
`PGPASSWORD`. The dump keeps the complete source capacity row; a destination volume is
bound separately at restore.

## Fresh-target restore

```sh
make retained-restore RESTORE_ARGS='--bundle /private/bundle --destination-root /private/restored-root --actor "Operator name" --reason "Isolated restore proof"'
```

The destination database is the disposable test database named by `TEST_DATABASE_URL`
and `TEST_MIGRATION_DATABASE_URL`; the existing test-database guards refuse product,
development and demo targets, and the command refuses a database that already exists,
a destination root that is not new or empty, and a destination that is the bundle's own
database or root. It re-verifies the bundle's manifest, dump and inventory digests, then
derives a `pg_restore` list from the dump's table of contents that omits exactly the
`TABLE DATA public.retained_storage_capacity` entry; zero or several matching entries
refuse. Every other schema, data, graph, audit and accounting entry is restored in one
transaction with `--exit-on-error`, triggers enabled and `alembic_version` untouched.

Files are copied from the bundle to the destination root under whole-volume exclusion
with each recorded digest re-verified, and every blob and pin the restored database
references must then exist there. The restored schema revision, catalogue epoch and
fingerprint, graph counts, reservations and budgets must equal the bundle's source
snapshot, and the destination must have no capacity row. Only then is the destination
device bound by a first insert that carries the source floor, outstanding reserve and
measurement digest, so the deferred accounting trigger proves the restored reservations
still sum to that reserve. One strict `retained_storage` audit event records the backup
identity, source and destination addresses and devices, and whether they differ. Published
transaction identities in the restored graph are unchanged. A restore whose source and
destination share one device is recorded as such and does not prove the distinct-device
branch.
