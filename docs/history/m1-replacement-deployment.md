# M1 replacement deployment and rollback plan

> Historical planning record from September 2026, preserved for its measurements and
> decisions at the time. Status, image pins and host observations below are not current
> deployment instructions or release approval. Use [production deployment](../ops/deploy-production.md)
> and [workbench rollout](../ops/scientific-workbench-rollout.md) for current procedures.

This plan moves beta from the images published at `7b170d3` and the frozen schema
baseline `pre_user_20260827_01` (revision 0001) to the M1 candidate
(`feat/scientific-workbench` at `b2efb601`, the verified M1 commit; schema head `job_failure_detail_20260906_01`,
revision 0028). It records what is on the destination host, the two ways the move can be
made, what each needs in disk, time and memory, how the data is protected before the
window, how to prove a restored copy matches, and how to go back. The choice between the
two strategies is the user's; this document does not make it.

Nothing here has been run on beta. Every duration is marked measured (with where it was
measured) or unmeasured. The release content itself — the six-container topology, the
storage mount rules, the capability flags, the capacity bounds — is in
[the R2 rollout plan](scientific-workbench-rollout.md) and is not repeated except where a
step depends on it. The one-off command shapes (compose `run --rm --no-deps` with the
owner connection string and `PGOPTIONS` timeouts) are in
[the canonical-unit procedure](../ops/scientific-data-rollout-20260905.md), "One-off production
commands".

## What is on beta today

Read-only measurements taken 2026-09-06 21:56 UTC from the box, without changing anything.

| Item | Measured value |
| --- | --- |
| Instance | EC2 t4g.medium, 2 vCPU, `free -m` total 3,831 MiB (3.7 GiB), no swap; 928 MiB used, 2,555 MiB available with the current four-container stack |
| Root volume `/dev/root` | 20 GB, 12.8 GB used, 7.8 GB free (63 %) |
| Data volume `/dev/nvme1n1` at `/srv/fermplot` | 20 GB (20,957,446,144 bytes), 15.0 GB used, 4.8 GB free (4,823,826,432 bytes, 76 % used) |
| Database `fermplot` | 13,972,069,399 bytes (13.97 GB); PostgreSQL 16.15 in `postgres:16-alpine` |
| Schema | `alembic_version` = `pre_user_20260827_01` |
| PostgreSQL settings | `max_connections` 100, `shared_buffers` 128 MB, `work_mem` 4 MB, `maintenance_work_mem` 64 MB, `max_wal_size` 1 GB |
| `measurements` | 8,723,054,592 bytes total with indexes and TOAST; planner row estimate 6,247,992 |
| `measurements_raw` | 2,636,283,904 bytes; estimate 5,995,533 rows |
| `measurements_normalized` | 2,534,375,424 bytes; estimate 6,171,697 rows |
| `assay_results` | 39,763,968 bytes; estimate 126,248 rows (exact count from the 2026-09-05 backup: 134,283) |
| Everything else | under 10 MB per table; `runs` 1,010 rows, `uploaded_files` 1,005, `data_sources` 962, `ingestion_jobs` 1,014 |
| Uploads `/srv/fermplot/uploads` | 3,030 files, 73,275,043 bytes (73 MB) |
| Corpus staging `/srv/fermplot/corpus` | 70,185,984 bytes (70 MB) |
| Running images | `ghcr.io/sophieships/fermplot-backend:latest` (`22ea88b72a4a`, 593 MB) and `fermplot-frontend:latest` (`885e23c66cd9`, 230 MB), published from `7b170d3`; three legacy `sophieships/fermplot` images also present |
| Backups | root cron `17 9 * * *` runs `scripts/ops/pg-backup-to-s3.sh`: `pg_dump | gzip | aws s3 cp` to `s3://fermplot-backups-695259538164/beta/<UTC date>.sql.gz`. Last three: 2026-09-04 (1,008,957,652 bytes), 2026-09-05 and 2026-09-06 (1,008,957,654 bytes each) |

The row figures for the three large tables are PostgreSQL's planner estimates
(`reltuples`), not exact counts; the canonical-unit rehearsal counted 6,247,992 rows in
each of `measurements_normalized` and `measurements` on the 2026-09-05 backup. The three
dumps being within two bytes of each other says the database has not materially changed
since 2026-09-04. The S3 timestamps (09:17:05) record when each multipart upload was
initiated, not when it finished, so the nightly dump's duration is unmeasured.

An earlier read the same evening (21:47 UTC, recorded in the acceptance ledger) reported
4.5 GB free, 13 GB database and 1,030 upload files at 77 MB; the table above uses the
later, byte-exact read. The 3,030 files against 1,005 `uploaded_files` rows means the
upload tree holds more than one file per upload record; which files those are was not
checked and does not change the space arithmetic.

### What the data is

Every one of the 1,010 runs belongs to workspace "Demo Lab" and comes from the synthetic
1,000-run company-history corpus of [deployment](../ops/deploy-production.md) section (o) plus
the ten-run QA seed that preceded it (the canonical-unit rehearsal's data checks show
1,000 declared run origins and 10 absent ones; confirm with the query in "Proving a copy
matches"). There are 3 user accounts and 5 workspaces. No real pilot data exists on
beta, so a wrong step costs no scientific record.

The user has nonetheless decided that the beta database and its files are preserved
regardless of strategy: no reset, no discarded history, no rewritten migration files, no
manual `alembic stamp`. Under strategy A the database is migrated in place and stays the
live database. Under strategy B it stops being the live database and is kept, unchanged
and read-only, on the same volume. Both keep every byte; only A keeps the accounts,
workspaces and audit history live.

## The migration beta needs

Twenty-seven revisions, `0002` through `0028`, listed with their revision IDs in
[the R2 rollout plan](scientific-workbench-rollout.md). Two of them update every row of
the large tables:

- `0011_run_origin.py` (`run_origin_20260903_01`), part of the never-deployed
  canonical-unit release. In the canonical-unit rehearsal it alone logged 20,430 s
  (5 h 40 min) on a 32 GiB Apple M2 Max, and the chain `0002`–`0014` run as one
  transaction took 28,389 s (7 h 53 min). The database grew from 8.53 GiB to a sampled
  peak of 27.49 GiB during it.
- `0017_acquisition_identity.py` (`acquisition_identity_20260905_01`), part of this
  release. It adds two UUID columns and their indexes to `measurements_raw`,
  `measurements_normalized`, `measurements` and `assay_results`, adds a JSONB
  `observation_origin` column to the last two, then runs one `UPDATE` over every row of
  each. It has never been run against a restored beta backup.

The canonical-unit release also requires applying the reviewed plan in
`docs/ops/canonical-unit-plan-20260905.json` between `0015` and `0016` (measured
24.52 s to apply in the rehearsal, with a preview and a no-op replay around it). A
database migrated in place therefore runs five one-off stages, not two.

### Disk arithmetic for `0017`

A PostgreSQL `UPDATE` does not overwrite a row. It writes a new row version and leaves
the old one in place as dead space until `VACUUM` reclaims it, and because the new
`acquisition_id` columns are indexed before the backfill runs, every index on those
tables also receives a new entry per row. During the statement, each table and its
indexes therefore approach twice their size. From the measured totals:

| Table | Measured total | Growth during the update, worst case |
| --- | ---: | ---: |
| `measurements` | 8.72 GB | +8.72 GB |
| `measurements_raw` | 2.64 GB | +2.64 GB |
| `measurements_normalized` | 2.53 GB | +2.53 GB |
| `assay_results` | 0.04 GB | +0.04 GB |
| New columns (two UUIDs on 18.4 M rows, JSONB origin on 6.4 M rows) | | about +1.2 GB |
| WAL | | at least 1 GB (`max_wal_size` is a checkpoint target, not a ceiling; the rehearsal peak was 1 GiB) |
| **Total** | | **about 16 GB** |

Beta has 4.8 GB free on the data volume. **That does not cover `0017`.** A migration
that runs out of disk mid-statement leaves PostgreSQL unable to write WAL; the server
stops, the transaction is rolled back on recovery, and the dead row versions it wrote
are reclaimed only by a later `VACUUM`. It is not a partial success and it is not safe
to retry without more space.

Volume growth needed:

- **`0017` alone, from the present 14 GB database and nothing else on the volume:**
  15.0 GB used + 16 GB peak growth = 31 GB, so a 40 GB volume is the arithmetic minimum
  with about 9 GB of margin.
- **The whole chain `0002`–`0028` in one window:** the canonical-unit rehearsal grew the
  database 3.2× (8.53 GiB to 27.49 GiB peak) before `0017` was ever reached. Applied to
  13.97 GB that is a peak near 45 GB before `0017` adds its own 16 GB, unless
  autovacuum reclaims the earlier dead space in time, which nothing guarantees inside
  one window. The 80 GB figure from the canonical-unit procedure stands as the safe
  choice for strategy A.
- gp3 volumes grow online (`aws ec2 modify-volume --size N`, then `resize2fs` on
  `/dev/nvme1n1` if the filesystem is on the whole device, `growpart` first if `lsblk`
  shows a partition). Growth is one-way: a volume cannot shrink, so getting back to
  20 GB later means a new volume and a copy. gp3 list price in us-east-1 is
  $0.08 per GB-month, so 80 GB is about $6.40 a month against $1.60 today.

## Strategy A — in-place upgrade `0001` to `0028`

Beta's database is migrated where it stands. Accounts, workspaces, run identifiers,
upload records and audit history all survive with their current identifiers. The price is
the longest window of the two (the chain has already taken eight hours on a machine much
faster than beta) and the disk growth above.

### Before the window

1. **Timed rehearsal on the runner host.** Download the newest dump on the Mac
   (`aws s3 cp s3://fermplot-backups-695259538164/beta/<date>.sql.gz`; the box's
   instance profile is write-only and cannot fetch it), copy it to the runner host, and
   restore it into a new `postgres:16-alpine` container with its own volume and port.
   The existing `fermplot-db` on port 5532 belongs to the CI runners and is not touched.
   Run the five stages below with the same `PGOPTIONS`, sampling `df`,
   `pg_database_size` and `pg_current_wal_lsn` every few seconds, and record wall time,
   peak database size, peak WAL and minimum free space per stage. Restore of the
   2026-09-05 dump took 299 s on the Mac and 284 s on a six-core Ubuntu machine; the
   rest is unmeasured for `0016`–`0028`. the runner host has 6 cores, 31 GiB and NVMe, so
   its timings are a lower bound for beta, not a forecast.
2. **Grow the data volume** to the chosen size and confirm `df -h /srv/fermplot` and
   `findmnt /srv/fermplot` show the new size on the same device.
3. **Publish pinned images** from `b2efb601` with `make publish-images` and confirm
   `docker buildx imagetools inspect ghcr.io/sophieships/fermplot-backend:sha-b2efb601`
   and the frontend tag exist. Do not use `:latest` for either direction.
4. **Preserve the rollback images and deploy directory.** The images running now are
   `:latest` and that tag will move. On the box:
   `docker image tag ghcr.io/sophieships/fermplot-backend:latest ghcr.io/sophieships/fermplot-backend:rollback-7b170d3`
   and the same for the frontend, then
   `sudo cp -a /srv/fermplot/deploy /srv/fermplot/archive/deploy-7b170d3`. The old
   compose files define four services and the old upload mount; rollback needs them as
   they are. Whether a `sha-7b170d3` tag exists in GHCR was not verified; the local tag
   removes the dependency.
5. **EBS snapshot** of `vol-0160b910217317e1a`. It covers `pgdata`, `uploads`, the
   corpus and the deploy directory in one crash-consistent image and lives off the
   volume. Duration unmeasured; the volume stays usable while it runs.
6. **Resident set of the six-container prototype**: measured, see "Memory". Nothing to
   do here unless the instance is resized.

### In the drained window

Every command runs in `/srv/fermplot/deploy` with
`docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml`
(`dcp` below).

1. **Block traffic.** Return 503 from the host nginx vhost or pause the Cloudflare
   proxy; then `dcp stop nginx frontend backend` (and `worker` if the running compose
   defines it), leaving `db` up. Seconds.
2. **Confirm the drain.**
   `docker exec fermplot-db psql -U fermplot -d fermplot -Atc "select count(*) from pg_stat_activity where datname='fermplot' and backend_type='client backend' and pid<>pg_backend_pid()"`
   must print `0`, and `select count(*) from ingestion_jobs where status in ('running','pending')`
   must be `0` or explained.
3. **Final backup, database.** `mkdir -p /srv/fermplot/backups`, then
   `dcp exec -T db pg_dump -U fermplot fermplot | gzip > /srv/fermplot/backups/pre-m1-0001-$(date -u +%Y%m%dT%H%M%SZ).sql.gz`;
   `gzip -t` it, record `sha256sum` and size (expect about 1.0 GB), and push a copy to
   S3 under a distinct key with
   `sudo FERMPLOT_BACKUP_PREFIX=beta/pre-m1 /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh`
   so the nightly object for the day is not overwritten. Duration unmeasured (the nightly
   run's completion time is not recorded, see above).
4. **Final backup, files and state.** `find /srv/fermplot/uploads -type f | wc -l`
   (3,030), `du -sb /srv/fermplot/uploads` (73,275,043), then
   `cd /srv/fermplot/uploads && find . -type f -exec sha256sum {} + | sort -k2 > /srv/fermplot/backups/uploads-pre-m1.sha256`.
   Record `alembic_version` (`pre_user_20260827_01`), `df -B1 /srv/fermplot`,
   `stat -c '%d %n' /srv/fermplot /srv/fermplot/uploads /srv/fermplot/pgdata` (all three
   must show the same device number) and `docker image inspect --format '{{.Id}}'` of
   both running images. Seconds.
5. **Stop the database and copy `pgdata`.** `dcp stop db`, then
   `sudo cp -a /srv/fermplot/pgdata /srv/fermplot/archive/pgdata-0001-<timestamp>` and
   `sudo chmod -R a-w` on the copy. This is the fast rollback path and is why the volume
   is grown first: 14 GB will not fit in 4.8 GB. Copying 14 GB on gp3 at its 125 MB/s
   baseline is on the order of four minutes for the read alone; unmeasured.
6. **Sync the new deploy directory** per [deployment](../ops/deploy-production.md) (d)(2) and
   set `.env.prod`: `IMAGE_TAG=sha-b2efb601`, `UPLOAD_STORAGE_DIR=/app/storage/uploads`,
   every `FEATURE_*_ENABLED` absent or `false`, `WORKSPACE_ENFORCEMENT_ENABLED=true`.
   `dcp config --images` must list the pinned tags.
7. **Move the upload directory** exactly as the R2 rollout plan's "Host directory move"
   says: `sudo mkdir -p /srv/fermplot/storage && sudo mv /srv/fermplot/uploads /srv/fermplot/storage/uploads && sudo chown 999:999 /srv/fermplot/storage /srv/fermplot/storage/uploads`.
   A rename within one filesystem: no bytes copied, same device number, milliseconds.
   `ls -ln /srv/fermplot` must not show `uploads` any more.
8. **Start the database only.** `dcp up -d db`; wait for `pg_isready`.
9. **Migrate in five stages**, each its own one-off container bypassing the entrypoint,
   with `PGOPTIONS='-c statement_timeout=0 -c lock_timeout=0'` verified by `SHOW` first,
   recording wall time, `df`, database size and WAL after each:
   1. `alembic upgrade lease_token_20260904_01` (`0002`–`0014`; 28,389 s on the Mac,
      contains the `0011` whole-table update; unmeasured on beta).
   2. `alembic upgrade sample_imports_20260905_01` (`0015`; 1.19 s on the Mac).
   3. Canonical plan: preview, apply, replay with `app.db.adopt_canonical_units` and the
      reviewed JSON mounted read-only (9.99 / 24.52 / 6.07 s on the Mac). The replay
      must report zero catalog changes and zero changed runs.
   4. `alembic upgrade acquisition_identity_20260905_01` (`0016`–`0017`; unmeasured
      anywhere against beta-sized data; the disk arithmetic above applies here).
   5. `alembic upgrade head` (`0018`–`0028`; unmeasured), then `alembic current` must
      print `job_failure_detail_20260906_01` and `alembic check` must pass.
   Never `alembic stamp`, never edit `alembic_version`.
10. **Reclaim dead space.** `VACUUM (ANALYZE) measurements_raw, measurements_normalized, measurements, assay_results`
    through `psql`. It does not shrink the files but makes the dead half of each table
    reusable and refreshes the planner statistics the new indexes need. Unmeasured.
11. **Start services in order.** `dcp up -d backend` (the entrypoint runs
    `alembic upgrade head`, which is now a no-op, repairs the application role, seeds
    the metric catalogue and runs the readiness probe), then `worker`,
    `response-runtime`, `frontend`, `nginx`.
12. **Verify** (below), then reopen traffic.

Retained-storage measurement and apply, pilot catalogue registration and the
historical-evidence inventory follow the R2 rollout plan's steps 3 through 5, after the
stack is healthy and with `FEATURE_RESPONSES_ENABLED` still `false`.

### Rollback, strategy A

Any failure in stages 9.1 through 9.5 leaves the earlier stages committed. Read the real
stamp with `alembic current` before deciding anything. Do not downgrade: the baseline
refuses it and `0017` raises on downgrade by design.

1. `dcp down` (containers only; never `-v`). Seconds.
2. Move the migrated data aside: `sudo mv /srv/fermplot/pgdata /srv/fermplot/archive/pgdata-failed-<timestamp>`.
   Keep it for the post-mortem.
3. Restore `pgdata`: `sudo mv /srv/fermplot/archive/pgdata-0001-<timestamp> /srv/fermplot/pgdata && sudo chmod -R u+w /srv/fermplot/pgdata`.
   A rename, seconds. If the copy in step 5 was not taken, restore from the dump into a
   fresh `pgdata` instead (`initdb` by the container, then
   `gzip -dc <dump> | dcp exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1`):
   about 300 s on the rehearsal hosts, unmeasured on beta. The EBS snapshot is the third
   option: create a volume from it, attach and mount it in place of the current one;
   unmeasured, and it changes the device number (see "Device identity").
4. Restore uploads: `sudo mv /srv/fermplot/storage/uploads /srv/fermplot/uploads` and
   verify with `cd /srv/fermplot/uploads && sha256sum -c /srv/fermplot/backups/uploads-pre-m1.sha256 --quiet`.
   Seconds for the move; the checksum pass over 73 MB is seconds.
5. Restore the deploy directory: `sudo rsync -a --delete /srv/fermplot/archive/deploy-7b170d3/ /srv/fermplot/deploy/`,
   set `IMAGE_TAG=rollback-7b170d3` in `.env.prod` (the local tags from "Before the
   window"), `dcp up -d` without `pull`. About a minute for the containers to become
   healthy.
6. Health checks from [deployment](../ops/deploy-production.md) (d)(5), `alembic_version` =
   `pre_user_20260827_01`, the row counts in "Proving a copy matches". Reopen traffic
   only after they pass.

## Strategy B — replacement stack with a fresh database and a reloaded corpus

The old database and uploads are retired to a read-only archive on the same volume. A new
database is created empty by the `postgres` image, migrated to `0028` by the ordinary
backend entrypoint (which is exactly how `make ci-integration` builds every test
database), and the corpus is loaded again through the supported loader after the window.
The downtime is minutes, the migration runs no whole-table rewrite, and the archive is
never modified. The price: the three accounts and five workspaces are recreated by hand
and get new identifiers, every run and upload gets a new identifier, and the audit history
lives only in the archive. The loader recreates data, never accounts.

### Space

| Item | Size |
| --- | ---: |
| Archived `pgdata` (database 13.97 GB plus 705 MB WAL) | 14.0 GB, unchanged |
| Archived uploads | 73 MB, unchanged |
| Corpus staging (already present) | 70 MB |
| New database after the reload: about 11 MB per run at the old schema per [deployment](../ops/deploy-production.md) (o), plus the `0017` columns and indexes | 12–13 GB, estimate |
| New database WAL | up to 1 GB |
| New upload copies written by the loader | about 70 MB |
| Final dump kept on the volume | 1.0 GB |
| **Volume total** | **about 29 GB** |

A 20 GB volume does not hold both. Strategy B also needs the volume grown, to at least
40 GB, or the archive moved off the volume first (`tar` to S3 or an EBS snapshot, then
delete; the user's preservation decision means "moved", never "deleted without a copy").
The old-corpus deploy note that "300 runs (about 3.3 GB) fits the volume as it stands"
does not apply while the archive shares the volume.

### Before the window

Items 3, 4 and 5 of strategy A apply unchanged (pinned images, rollback tags and deploy
copy, EBS snapshot). The rehearsal is different and was run as the M1 prototype
deployment on the runner host: a fresh database migrated from empty by the entrypoint,
then representative data loaded through the supported upload API and ingestion worker.
Of the four numbers this strategy was missing, three are now measured and one is not.

| Number | Value | Where it came from |
| --- | --- | --- |
| Entrypoint migration time from an empty database | **41 s** for all 28 revisions, then the application role repair, the catalogue seed (43 metrics) and the development personas | `docker compose ... up -d --wait` on the the runner host prototype, acceptance ledger entry of 2026-09-06 16:05 PT; 6 cores, 31 GiB, NVMe |
| `docker stats` for the six containers | 662 MiB idle, 821 MiB peak | "Memory" below, measured at `e980546f` |
| Database size after the load | **66 MB** (69,205,015 bytes) for 10 runs and 20,201 measurements | `pg_database_size` on the prototype, 2026-09-07 00:20 UTC |
| Loader per-run rate and total for `company-full` | **not measured** | see below |

Two cautions about those figures. The prototype's 41 s is a lower bound for beta: a
t4g.medium has two slower cores and a network-attached volume, and this host has six
cores and local NVMe. And the 66 MB database size is for the ten-run QA corpus, not the
1,000-run company-history corpus this strategy reloads; it is not a substitute for the
12-13 GB estimate in "Space" above, only evidence that the schema itself costs little.

The loader rate is **not measured on this prototype**. The prototype loaded ten QA CSVs
through `POST /api/upload` and the ingestion worker, because
`seed_demo_corpus --profile qa` signs in over `/api/auth/login`, which does not exist
while the prototype runs with authentication disabled. That path is not
`seed_demo_corpus --profile company-full` and its ten-file timing says nothing useful
about 1,000 runs. The 10.9 s per run measured on an M-series Mac and the 5-9 h budget
for a t4g.medium in step 14 remain the only figures, and both are unmeasured on beta.

Check one thing on the prototype that this plan could not: whether the corpus in
`/srv/fermplot/corpus/company_history_1k/` (generated for `7b170d3`) still matches what
`seed_demo_corpus --profile company-full` generates at `b2efb601`. The loader verifies
every checksum against its manifest, so a stale copy fails loudly rather than loading
wrong data, but a regeneration and 70 MB `rsync` should be planned rather than
discovered in the window.

### In the drained window

Steps 1 through 4 of strategy A (block traffic, confirm the drain, final dump with
checksum and S3 copy, upload checksums and state record) apply unchanged. Then:

5. **Stop the database.** `dcp stop db`; then `dcp down` (no `-v`).
6. **Archive.** `sudo mkdir -p /srv/fermplot/archive`, then
   `sudo mv /srv/fermplot/pgdata /srv/fermplot/archive/pgdata-0001-<timestamp>`,
   `sudo mv /srv/fermplot/uploads /srv/fermplot/archive/uploads-<timestamp>`, and
   `sudo chmod -R a-w /srv/fermplot/archive`. Renames: milliseconds. Confirm with
   `cd /srv/fermplot/archive/uploads-<timestamp> && sha256sum -c /srv/fermplot/backups/uploads-pre-m1.sha256 --quiet`.
7. **Create the new directories.** `sudo mkdir -p /srv/fermplot/pgdata /srv/fermplot/storage/uploads`,
   `sudo chown 70:70 /srv/fermplot/pgdata && sudo chmod 700 /srv/fermplot/pgdata`,
   `sudo chown 999:999 /srv/fermplot/storage /srv/fermplot/storage/uploads`. The
   ownership rules are [deployment](../ops/deploy-production.md) (b), "Data directory
   ownership".
8. **Sync the deploy directory and `.env.prod`** as in strategy A step 6. Keep
   `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL` and
   `MIGRATION_DATABASE_URL` as they are: the `postgres` image creates the role and
   database from those values on an empty data directory, so the connection strings stay
   valid.
9. **Start the database.** `dcp up -d db`. `initdb` on an empty directory: seconds.
10. **Start the backend alone.** `dcp up -d backend`. The entrypoint runs
    `alembic upgrade head` from nothing through all 28 revisions, runs
    `app.db.app_role` (the `fermplot_app` role does not exist yet, which is why
    `REPAIR_APP_DB_ROLE=1` is on in production), seeds the metric catalogue and runs the
    readiness probe. `make ci-integration` does this on every run in well under a
    minute on a developer machine, and took 41 s on the the runner host prototype;
    unmeasured on a t4g.medium. Confirm `alembic_version` =
    `job_failure_detail_20260906_01` and `docker logs fermplot-backend` shows the
    catalogue row count.
11. **Apply the canonical-unit plan. Mandatory, not optional.** The metric catalogue
    the entrypoint seeds carries no canonical unit on any of its 43 metrics
    (`MeasurementType.default_unit_id` is null). Pilot catalogue plan registration
    compares each approval's `canonical_unit_id` against that column and refuses the
    whole plan with `canonical_target_mismatch` when it is null, so on a fresh database
    no pilot plan can be registered and no response can be computed until this runs.
    Run all three parts, in this order, with the reviewed plan mounted read-only and the
    one-off command shape of
    [the canonical-unit procedure](../ops/scientific-data-rollout-20260905.md):

    1. Preview: the `run --rm --no-deps` invocation of
       `python -m app.db.adopt_canonical_units --plan /run/canonical-unit-plan.json
       --actor <name>` with
       `/srv/fermplot/deploy/canonical-unit-plan-20260905.json` bind-mounted read-only
       at `/run/canonical-unit-plan.json`, and no `--apply`. Read what it proposes
       before going on. The runner image carries no `docs/` tree, so the plan has to be
       mounted; it is not inside the image.
    2. Apply: the same command with `--apply`.
    3. Replay: the same `--apply` command again. It must report zero catalogue changes
       and zero changed runs; anything else means the apply did not settle and the
       window stops here.

    Measured on the the runner host prototype on 2026-09-06, on images from `d7894c77`,
    against a database migrated from empty by this same entrypoint: 39 catalogue
    changes, 0 changed runs, replay 0/0. Neither the plan file nor
    `app.db.adopt_canonical_units` changed between `d7894c77` and the current candidate.
    On an empty database the command touches the catalogue only — there are no assay
    rows to convert — so it is fast and carries no data risk. The order matters: run it
    before the corpus reload and before any pilot plan registration.
12. **First administrator.** `dcp exec backend python -m app.db.bootstrap_admin` over
    `ssh -t`, run by Sophie, with the project address (`sophie@fermplot.com`); then
    `python -m app.db.ensure_demo_workspace` for `demo-lab`, per
    [deployment](../ops/deploy-production.md) (e) and (o). Interactive; a few minutes.
13. **Start the rest.** `dcp up -d worker response-runtime frontend nginx`; health
    checks; reopen traffic. The site is up with an empty Demo Lab.

### After the window

14. **Reload the corpus** from the Mac: `uv run python -m app.db.seed_demo_corpus --profile company-full`
    (or the in-container `load_demo_corpus --manifest /corpus/company_history_1k/manifest.jsonl --workspace demo-lab --actor <name>`
    when the staging copy is confirmed current). It runs detached on the box, writes
    `/srv/fermplot/corpus/load-company_history_1k.log`, and resumes from its ledger if
    interrupted. Measured 10.9 s per run on an M-series Mac, about 3 h for 1,000 runs;
    the deployment doc budgets 5–9 h on a t4g.medium; unmeasured there. The load runs
    while the site is open; it is ordinary ingestion.
15. **Re-run the canonical-unit replay after the reload.** The catalogue was already
    adopted in step 11; this is a check, not a second adoption. The reviewed plan of
    2026-09-05 was written against the old database, whose corpus was loaded before unit
    resolution existed, so the assay counts it quotes will not match a reloaded
    database. Run `adopt_canonical_units --plan ... --apply` once more and confirm zero
    catalogue changes and zero changed runs. A non-zero count means the reload wrote
    assays whose units the plan still converts; read the report before accepting it.
16. **Recreate the accounts.** Invite the two remaining users and recreate the four
    workspaces other than Demo Lab through the normal access-request and invite flow.
    Their identifiers change; nothing links them to the archive.

Retained storage, pilot catalogue and readiness inventory then follow the R2 rollout
plan's steps 3 through 5 as in strategy A.

### Rollback, strategy B

The archive is the pre-window database, untouched. Rollback is the reverse of steps 5
through 8 and loses only what was created in the new stack.

1. `dcp down` (never `-v`). Seconds.
2. `sudo mv /srv/fermplot/pgdata /srv/fermplot/archive/pgdata-m1-abandoned-<timestamp>`
   and `sudo mv /srv/fermplot/storage /srv/fermplot/archive/storage-m1-abandoned-<timestamp>`.
   Keep them.
3. `sudo mv /srv/fermplot/archive/pgdata-0001-<timestamp> /srv/fermplot/pgdata && sudo chmod -R u+w /srv/fermplot/pgdata`,
   `sudo mv /srv/fermplot/archive/uploads-<timestamp> /srv/fermplot/uploads && sudo chmod -R u+w /srv/fermplot/uploads`.
   Renames, seconds. Verify the upload checksums as in step 6.
4. Restore the deploy directory and pin `IMAGE_TAG=rollback-7b170d3` exactly as strategy
   A rollback step 5; `dcp up -d`. About a minute.
5. Health checks, `alembic_version` = `pre_user_20260827_01`, row counts. Reopen.

## Database and file consistency rules

**What must be captured together.** The database (as a stopped `pgdata` copy, or a
`pg_dump` taken with no application connections open), the upload tree, the value of
`alembic_version`, the deploy directory with its `.env.prod`, and the image digests are
one set. Capture them inside the same drained interval, with every application container
stopped, and label them with the same timestamp. A dump taken while the API was still
writing, or an upload tree copied after the database, is not a matching set.

**Which direction is safe.** Retained files are finalised on disk before the database
row that references them is written. A file tree that is newer than its database can
hold unreferenced files, which is wasted space and nothing worse. A database newer than
its file tree references files that do not exist and is not recoverable by any step in
this plan. Restore the two from the same set, and if the sets must differ, the files must
be the newer one.

**EBS snapshots.** A snapshot of `vol-0160b910217317e1a` captures `pgdata`, uploads,
corpus and deploy together, which is why it is the pre-window safety net. It is
crash-consistent: taken with the database running it is equivalent to a power loss and
PostgreSQL recovers from WAL on start; taken with the database stopped it is clean.
Prefer stopped.

### Proving a copy matches

Run the same queries on the source before the window and on any restored or archived
copy afterwards, and compare line by line:

```sql
select version_num from alembic_version;
select 'users', count(*) from users
union all select 'workspaces', count(*) from workspaces
union all select 'runs', count(*) from runs
union all select 'corpus_runs', count(*) from runs where metadata->>'corpus_run_key' is not null
union all select 'uploaded_files', count(*) from uploaded_files
union all select 'data_sources', count(*) from data_sources
union all select 'ingestion_jobs', count(*) from ingestion_jobs
union all select 'samples', count(*) from samples
union all select 'assay_results', count(*) from assay_results
union all select 'measurements_raw', count(*) from measurements_raw
union all select 'measurements_normalized', count(*) from measurements_normalized
union all select 'measurements', count(*) from measurements;
select md5(string_agg(id::text || coalesce(email, ''), ',' order by id)) from users;
select md5(string_agg(id::text || slug, ',' order by id)) from workspaces;
select md5(string_agg(id::text || filename || file_size::text, ',' order by id)) from uploaded_files;
```

Expected from the ledger and the 2026-09-05 rehearsal: 3 users, 5 workspaces, 1,010
runs, 134,283 assay results, 6,247,992 rows in each of `measurements_normalized` and
`measurements`. The exact counts on the three large tables take minutes on beta
(sequential scans over 14 GB); the planner estimates in the measurement table are not a
substitute for them. The `md5` digests are identity checks for the small tables,
ordered by `id` so the same rows always give the same digest; the columns they use
(`users.email`, `workspaces.slug`, `uploaded_files.filename` and `file_size`) are in
`backend/app/models/domain.py`. The queries have not been run against beta; run them
once before the window and keep the output as the reference.

For files: the count (3,030), the byte total (73,275,043) and `sha256sum -c` against the
manifest taken in the window. All three, not one.

For a dump restored into a fresh cluster: the restore must run with `ON_ERROR_STOP=1`
and exit 0, and the same query set must match. `pg_restore --list` is not a proof; row
counts are.

### Device identity

The retained-storage capacity row records the device number (`st_dev`) of the upload
root as the process that applied the plan saw it, and every later writer is refused
with `retained_capacity_volume_mismatch` if its root reports a different device
([retained storage](../ops/retained-storage.md), "Apply"). Consequences for this deployment:

- The `uploads` move is a rename inside one filesystem and keeps the device number. A
  copy to a different filesystem would not. Confirm before and after with
  `stat -c '%d %n' /srv/fermplot/storage/uploads /srv/fermplot/pgdata`.
- Growing the volume in place keeps the device. Restoring the volume from an EBS
  snapshot creates a new block device and, in general, a new device number.
- No capacity row exists on beta before the window; it is created by the operator's
  `--apply` after the migration. Apply it only once the volume that will stay in
  service is the one mounted, and only from a container that mounts
  `/srv/fermplot/storage` at `/app/storage` (API, ingestion worker and response runtime
  all do; a host-side or macOS process sees a different device and must never run it).
- After the row exists, any volume replacement is a fresh-target restore through
  `make retained-restore`, which rebinds the device deliberately; a plain file copy to a
  new volume is refused by design.

## Memory

Six containers (`db`, `backend`, `worker`, `response-runtime`, `frontend`, `nginx`) on
3.7 GiB with no swap. The address-space caps the software enforces on itself are from
[the R2 rollout plan](scientific-workbench-rollout.md), "Capacity":

| Process | Cap | Source |
| --- | --- | --- |
| Response job child | 512 MiB `RLIMIT_AS` | `CHILD_ADDRESS_SPACE_BYTES`, `backend/app/workers/response_supervisor.py` |
| Preview child | 1 GiB `RLIMIT_AS` | `PREVIEW_ADDRESS_SPACE_BYTES`, `backend/app/workers/preview_supervisor.py` |
| Concurrent attempts per workspace | 2 | `ACTIVE_LIMIT_PER_WORKSPACE`, `backend/app/services/scientific_admission.py` |
| PostgreSQL | `shared_buffers` 128 MB, `work_mem` 4 MB per sort or hash per connection, `maintenance_work_mem` 64 MB | measured on beta |
| Database connections | API 10, ingestion worker 3 + 1 listener, response runtime 4 unpooled; 17 of the 80 left after the operator reserve | `scripts/check-worker-compose.py` |

Two job children at their cap plus one preview child at its cap is 2 GiB of address
space before the API, the ingestion worker, the frontend, nginx and PostgreSQL are
counted. Address space is not resident memory, and the caps are ceilings, not usage, so
this arithmetic says only that the host cannot be assumed to fit. The current
four-container stack uses 928 MiB with 2,555 MiB available.

### Measured resident set

Measured 2026-09-07 00:12-00:18 UTC on the the runner host prototype (6 cores, 31.27 GiB,
NVMe) running the six containers from `fermplot-backend:m1-e980546f` and
`fermplot-frontend:m1-e980546f`, both labelled
`org.opencontainers.image.revision=e980546ffaa1ac99b9cfe6840d5f105c70ba9111`. The
sampler ran `docker stats --no-stream --format "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"`
over the six container names every two seconds; the load was two
`POST /api/experiments/{id}/responses/recompute` batches (3 runs x 2 spec versions and
2 runs x 2 spec versions, both accepted 202) issued back to back while a thread posted
`POST /api/experiments/{id}/responses/preview` one at a time, paced one second apart.
All 26 response jobs finished `succeeded` in 31 seconds. Full method, per-sample files
and the command text: state directory
`evidence/m1/prototype-e980546f/memory-peak.md`.

`MemUsage` is the container's resident set as the kernel accounts it, not address space.

| Container | Idle (36 samples, 21 s) | Peak under load (114 samples, 37 s) |
| --- | ---: | ---: |
| `db` | 85.6 MiB | 93.8 MiB |
| `backend` | 199.7 MiB | 201.7 MiB |
| `worker` | 98.4 MiB | 98.6 MiB |
| `response-runtime` | 213.0 MiB | 358.1 MiB |
| `frontend` | 62.7 MiB | 62.7 MiB |
| `nginx` | 2.5 MiB | 3.2 MiB |
| **Total** | **662 MiB** | **818 MiB** |

The rise under load is 156 MiB, almost all of it in `response-runtime`. A second sampler
that ran continuously across a longer window, including a first attempt whose previews
were rejected by the rate limiter, saw 821 MiB; take **821 MiB as the measured peak**.
Idle after the burst was 666 MiB: the compute children are separate processes that exit,
so nothing is retained. Against beta's 2,555 MiB available, the 821 MiB peak is 32 % of
what is free and leaves 1,734 MiB of headroom. The six-container stack fits the
t4g.medium on this workload.

Two things the figures do not cover. The prototype holds 10 runs and 20,201
measurements, so PostgreSQL's working set is small and each response child reads little;
a study over a corpus-sized run set has not been measured. And beta has no swap, so an
overshoot is an OOM kill, not a slowdown — if a later measurement on production-sized
data lands near the limit, lower `ACTIVE_LIMIT_PER_WORKSPACE` or the address-space caps
and record why, or size the instance up before the window (a stop and start, which the
Elastic IP survives only if it is attached first).

### What the caps mean on one runtime container

The 2 GiB arithmetic above is a ceiling on address space, and on a deployment with one
`response-runtime` container it is not reachable. `docker top` during the burst showed at
most five processes in that container — the runtime parent, the response supervisor, the
preview supervisor, **one** `response_child` and **one** `preview_child` — never two
response children. `ResponseSupervisor.run_until_stopped` calls `run_once`, which claims
and runs exactly one attempt before looping
(`backend/app/workers/response_supervisor.py`), and the compose files define a single
`response-runtime` service with no replicas.
`ACTIVE_LIMIT_PER_WORKSPACE = 2` is an admission ceiling on active attempts per
workspace, not a runtime concurrency setting: the second attempt it admits waits in the
queue. The resident cost of compute on this topology is therefore one response child
plus one preview child — the 156 MiB rise measured above — not two response children
plus a preview.

## Readiness checklist

Every line is checked, with evidence recorded next to it, before the window is scheduled.

Technical, done by the operator or the verification lanes:

- [ ] Full `make ci`, `make ci-response-containment` and `make ci-scale` green on the
      exact candidate commit, with the commit SHA and durations recorded.
- [ ] Browser walkthrough of every M1 flow on the exact candidate commit, on the
      the runner host prototype, with screenshots saved (study creation and design, run
      binding, upload into a planned slot, response authoring, preview, recompute,
      matrix, summary, jobs, completion with stale-evidence acknowledgment, frozen
      evidence page, live and frozen export, light and dark, mobile layout).
- [ ] Prototype on the runner host deployed from the exact commit: fresh database
      migrated from empty by the entrypoint, representative data through the supported
      upload API and worker, checkpoints named.
- [x] Resident-set measurement of the six containers recorded in "Memory":
      662 MiB idle, 821 MiB peak, measured at `e980546f` on the runner host
      2026-09-07 00:12-00:18 UTC.
- [ ] Strategy A only: timed rehearsal of all five migration stages against the
      restored beta dump on the runner host, with per-stage wall time, peak database size,
      peak WAL and minimum free space recorded.
- [ ] Strategy B only: entrypoint migration time from empty recorded (41 s, done);
      corpus load rate and total for `company-full` recorded (NOT measured on the
      prototype); corpus staging copy confirmed current for the candidate commit
      (not checked).
- [ ] Pinned `sha-b2efb601` backend and frontend images exist in GHCR.
- [ ] Rollback images tagged locally on the box and the `7b170d3` deploy directory
      copied to `/srv/fermplot/archive/`.
- [ ] Data volume grown to the decided size and confirmed with `df` and `findmnt`.
- [ ] EBS snapshot of `vol-0160b910217317e1a` completed.
- [ ] The consistency queries above run once against the live database and their
      output saved as the reference.
- [ ] `.env.prod` for the new stack reviewed: pinned tag, storage path, every
      `FEATURE_*_ENABLED` absent or `false`.

Decisions only the user can make:

- [ ] Scientist review of the five methods and of the catalogue plan
      (`docs/contracts/scientific-specifications.md` and the pilot catalogue) recorded
      with a name and a date. Synthetic acceptance is not scientist approval.
- [ ] The pilot question written down, and the reviewer who will answer it named.
- [ ] A real, representative pilot dataset identified and its owner's consent recorded.
- [ ] Strategy A (in place, long window, identifiers kept) or strategy B (replacement,
      short window, corpus reloaded, accounts recreated) chosen.
- [ ] Data-volume growth size chosen (at least 40 GB for either strategy; 80 GB is the
      safe figure for A).
- [ ] Maintenance window chosen, long enough for the rehearsed duration plus rollback,
      and announced to the three account holders.

Do not switch beta or enable scientific capabilities until every line is checked.
