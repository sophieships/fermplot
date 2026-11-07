# Retained storage capacity, backup and restore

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
`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592` (8 GiB): four 2 GiB scalar
reservations, two of which a response job holds at once.

## Reconcile storage reservations

```sh
make retained-reconcile
make retained-reconcile RECONCILE_ARGS='--apply'
```

An upload, a screening preview and a corpus-loader entry each hold an `upload`
reservation while they write, and release it after their transaction commits (publish)
or after their files are removed (abandon). When that release itself fails, the writer
logs `... reservation <id> requires reconciliation` with the cause, and the reservation
stays `active`, charging its full ceiling against volume headroom until it is settled.

The ingestion worker (`python -m app.workers`) owns storage reservations. Every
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
  source, and so its durable directory, with the same id) or `screening-imports/<id>`,
  and `<id>_*` staging files at the root. `removed_paths` lists those files and the two
  directories, relative to the root. With `--apply` they are deleted first, holding the
  volume lock exclusively (a writer still running makes this refuse with
  `retained_storage_busy`) and after re-checking that no uploaded-file row has the id or names
  any of the paths (relative, or absolute under any mount point) and no data source has
  the id; then the writer's own abandon re-checks that every path, and any file named
  by a `cleanup_failed` upload audit event for `<id>`, is gone.
- `needs_operator`, with a `reason`: `writer_files_present` (something there is not
  plainly the writer's: a dotfile such as the corpus loader's `.fermplot-source.json`,
  a symlink, a nested directory, or a `cleanup_failed` file outside those paths),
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

A response attempt holds a `scalar` reservation while it prepares chunks. Each new chunk
moves its bytes from reserved to accounted when its blob row commits. When the attempt
fails, its child returns the unwritten reserve at once, unless a new chunk's file was
installed and its row did not commit. That reservation, and every reservation of an
attempt that ended without reaching its own release (the wall-time alarm, the post-grace
kill, a supervisor that died), stays `active` until the sweep or this command settles
it. The request id is the response job.

- `abandoned`: the attempt with the reservation's attempt id is released, more than
  `--older-than-hours` ago, and the reservation is still active, so its job did not
  publish with it. `removed_paths` lists the files under
  `.scientific-inputs/<workspace>/` that no blob row names and that were written before
  the attempt was released: chunk files an interrupted install left and `.pending-*`
  temporaries. With `--apply` they are deleted holding the volume lock exclusively
  (a live writer makes this refuse with `retained_storage_busy` after a short bounded
  wait) after re-checking that no blob or manifest source names them, and then the
  remaining reserve returns. Bytes of blobs the attempt committed stay accounted.
- `needs_operator`, with a `reason`: `attempt_unreleased` (no exit and backend proof
  yet), `attempt_recently_released`, `attempt_missing`, `writer_files_present`
  (something in the workspace's chunk tree is not a chunk file or pending temporary),
  or the refusal code from the removal or release.

## Stuck states

```sh
make stuck-states
make stuck-states STUCK_ARGS='--boot-id UUID --pid-namespace-inode N'
```

`python -m app.db.stuck_states` needs `DATABASE_URL`, reads in one read-only transaction
and writes nothing. It prints one JSON report with a count per machine and one row per
stuck row, each with its `machine` and `stuck`: `past_deadline` or `owner_absent`.

- `storage_reservation`, `past_deadline`: active for longer than the owner sweep's age
  plus one interval (25 hours by default), so the sweep has run on it and left it, or
  the ingestion worker is not sweeping. The worker log names the reason.
- `contained_attempt`, `owner_absent`: an unreleased response, preview or artifact
  attempt claimed under another boot or PID namespace than the live runtime's
  ([Stranded attempts](response-runtime.md#stranded-attempts)). Run the report inside the
  response runtime so the local identity is the runtime's, or pass both identity options.
- `corpus_load`, `owner_absent`: a corpus load ledger still `running` while no session
  holds its workspace's corpus lock, so no loader is working on it. The next load of that
  workspace and corpus takes it over.

A machine adds its rows in `MACHINES` in `backend/app/db/stuck_states.py`.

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

The backend image has no PostgreSQL client or Docker socket. Use `make retained-linux`
for Linux operators: the application coordinator keeps its volume exclusion and exported
snapshot open while a fixed host launcher runs the matching PostgreSQL 16 client in a
separate container. See the Linux commands below. The native `retained-backup` command
requires matching client binaries on the same host as its retained volume; a Mac-native
run does not prove Linux device admission.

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
devices, the SHA-256 of the exact derived restore TOC, and whether the devices differ.
The same TOC digest appears in the restore report; the complete source archive is unchanged.
Workspace allowances, graph rows and published
transaction identities are unchanged. A restore whose devices match is recorded as such
and does not prove the distinct-device branch.


## Linux launcher and release rehearsal

`make retained-linux` is a fixed host launcher for the existing storage, backup and restore
commands. It requires already-built application and PostgreSQL 16 images and records their
actual image IDs. No Docker CLI, socket or PostgreSQL server package enters the application
container. Credentials travel through named environment variables, never command arguments.
Only the hostname is translated for Docker; database, role, password, port and URL options
are preserved. The default translation is `host.docker.internal`, including the host gateway
entry, so the existing PostgreSQL 16 service on port 5532 can stay in place.

Mount the **shared parent** volume at `/app/storage`, with uploads under
`/app/storage/uploads`. The exclusion locks are siblings of `uploads`; mounting only
`uploads` would give different containers different locks. All API, ingestion, response
and operator processes must share this mount and have access to its directories. The
launcher uses the host caller's numeric UID/GID for both application and client containers
so private evidence files stay readable to that operator. A durable shared volume must
already grant that identity access. The disposable rehearsal initializes only its newly
created empty volume for this identity; it never changes ownership on an existing volume.

Prepare a private evidence directory outside Git and select the existing shared storage
volume. With `DATABASE_URL` and `MIGRATION_DATABASE_URL` already set privately:

```sh
make retained-linux RETAINED_LINUX_ARGS='backup --app-image BACKEND_IMAGE --pg-image postgres:16-alpine --storage-volume RETAINED_VOLUME --evidence /private/retained-evidence --window-seconds 600 -- --output /evidence/bundle'
```

The separator `--` introduces the existing operator's arguments. Paths under `/evidence`
are inside the private host evidence mount. Use the same launcher with operation `storage`
for measurement/apply. For restore, set both explicit test DSNs to the intended **new**
disposable destination and use a fresh writable volume:

```sh
make retained-linux RETAINED_LINUX_ARGS='restore --app-image BACKEND_IMAGE --storage-volume FRESH_VOLUME --evidence /private/retained-evidence --window-seconds 600 -- --bundle /evidence/bundle --destination-root /app/storage/uploads --measure-destination --output /evidence/destination-measurement'
make retained-linux RETAINED_LINUX_ARGS='restore --app-image BACKEND_IMAGE --storage-volume FRESH_VOLUME --evidence /private/retained-evidence --window-seconds 600 -- --bundle /evidence/bundle --destination-root /app/storage/uploads --binding /evidence/reviewed-binding.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Reviewed fresh restore" --report /evidence/restore-report.json'
```

The protocol accepts only dump, list and restore requests with confined evidence paths.
The parent acknowledges a client only after exit success and confirmed container absence.
EOF, rejected acknowledgements, coordinator exit and deadlines fail the operation. Cleanup
checks **every** UUID-owned coordinator/client name through a responding Docker daemon and
its exact ownership label, even when the CLI process already exited. It verifies absence
after removal; an already-absent container is success, a daemon/inspection failure is
unresolved. Per-invocation `*.cleanup.json` records those results. A failed backup has no
completed bundle marker, and failed invocation logs remain private for diagnosis.

`make ci-retained-restore` is an explicitly scheduled retained-evidence release gate, separate from the
ordinary CI lanes. It does real database restore and retained scalar replay, not a copied-file
simulation. It requires the final response schema followed by the reserved retained-storage
audit migration, **both caller-supplied test DSNs**, Docker, and a current **development**
backend image. The rehearsal entry point is `backend/scripts/retained_restore_rehearsal.py`. It imports
pytest and shared fixture modules from `backend/tests/`; the
production `runner` image intentionally lacks those test dependencies. Build a uniquely
named development image from the accepted source only when the database/container slot is
available:

```sh
docker build --file docker/backend/Dockerfile --target development --tag fermplot-retained-rehearsal:ACCEPTED_COMMIT ./backend
make ci-retained-restore RETAINED_RESTORE_ARGS='--app-image fermplot-retained-rehearsal:ACCEPTED_COMMIT --pg-image postgres:16-alpine --evidence /private/retained-rehearsal-new --window-seconds 600'
```

The test DSNs name the guarded base (for the current rehearsal, `fermplot_test_fs`). The
runner derives unique `<base>_<nonce>_source` and `<base>_<nonce>_restore` siblings through
`TestDatabaseConfig.for_sibling_database`; it neither resets nor alters the base. It:

1. Creates its own source database and volume, migrates the source, writes and ingests an
   authored two-row CSV through the real worker, and creates a real user session. It measures
   and applies an explicitly synthetic capacity plan through the operator CLI, testing absent
   capacity and exhausted allowance refusal before retained writes.
2. Prepares and publishes a retained response scalar, then reprocesses the original source through the
   worker and verifies the original canonical measurement identities have been replaced.
   It retains an active unknown upload charge, a published scalar reservation and an
   abandoned upload reservation. The subsequent bundle contains the later canonical
   generation and the immutable earlier scalar inputs.
3. Closes the source engine and disables `ALLOW_CONNECTIONS` on **only its owned source
   sibling** before restore. The restore container never mounts the source volume and
   explicitly proves source connection refusal. It restores to a fresh sibling and a
   bounded 128 MiB Linux tmpfs at the same mount path, asserting a genuinely different
   `st_dev`. This tmpfs proves portable binding logic; it is **not durable server evidence**.
4. Compares the restored graph/catalogue/accounting context, every reservation identity and
   state, retained root hash, exact typed scalar result, and TOC digest. It records root,
   device and exclusion-lock inode information, traps any live scientific-table read during
   replay, tests real session and membership revocation plus nonmember denial, and proves
   that direct mutation of the established device is still rejected. Damaged required files
   or archive bytes refuse; an interrupted real snapshot backup cannot publish a marker.

The source process enables the responses capability only inside this synthetic test process, as
neighboring response tests do; no product default or deployment capability changes. Normal
operators keep responses disabled. Human catalogue/capacity approval, a real Linux API
upload and response-worker admission, and deployed durable disaster recovery remain
separate evidence.

A successful rehearsal writes `linux-rehearsal.json`, `restore-proof.json`, the verified
bundle, reviewed synthetic plans, image identities and private process logs, then removes
only its own sibling databases and volume. A failure retains its source volume, database
siblings and evidence and writes `failed-resources.json`, including the source connection
restriction state. The destination tmpfs ends with its container and is not retained. Review
that file before any manual cleanup; never run a blanket database prune or reset the base
as recovery for this lane. The source may deliberately still have `ALLOW_CONNECTIONS false`.
