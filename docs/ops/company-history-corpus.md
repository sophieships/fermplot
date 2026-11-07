# The 1,000-run company-history corpus

Optional and its own step: about 1,000 runs and 6.2 M measurements, two orders of
magnitude more than `--profile qa`, and too large for the upload endpoint. It is
generated on the Mac, copied to the box, and loaded by a command inside the backend
container reading the read-only `/corpus` bind mount that `docker-compose.prod.yml`
declares.

**Check all four first:**

1. **Disk.** PostgreSQL grows by about 10-11 GB for the full 1,000 runs (about 11 MB per
   run: measurements plus raw/normalized siblings and their indexes), plus about 70 MB
   for the corpus on the host and 70 MB of retained upload copies under
   `/srv/fermplot/storage/uploads`. The 40 GB data volume also holds the `alpha_studies`
   corpus and the retained-storage floor and allowance ([empty-database-bootstrap.md](empty-database-bootstrap.md)). Check what is free, then
   grow the EBS volume ([deploy-production.md](deploy-production.md) (g)) or load a subset with `--limit`.

   ```bash
   ssh fermplot-alpha 'df -h /srv/fermplot'
   ```

2. **The workspace exists and is active.** `app.db.ensure_demo_workspace` does that, and
   step (e) of [deploy-production.md](deploy-production.md) has already run it. The loader refuses an archived or quarantined workspace.
3. **The metric catalog is seeded ([metric-catalog.md](metric-catalog.md)).** The loader resolves every corpus
   column to a metric before writing and refuses if the catalog is empty, naming the
   seed command. The container seeds it at start; verify with step 1 of [metric-catalog.md](metric-catalog.md) anyway.
4. **The corpus staging directory exists and `ubuntu` can write it.** Compose creates
   `/srv/fermplot/corpus` root-owned on first `up`, which `rsync` cannot write into:

   ```bash
   ssh fermplot-alpha 'sudo mkdir -p /srv/fermplot/corpus && sudo chown ubuntu:ubuntu /srv/fermplot/corpus && ls -ld /srv/fermplot/corpus'
   ```

   The container only reads it (`:ro`). The mount and the command exist on the box only
   after the current `docker-compose.prod.yml` has been synced and the backend
   container recreated (`up -d`; a running container never gains a volume) with an
   image that contains `app.db.load_demo_corpus`. Both are an ordinary deploy ([deploy-production.md](deploy-production.md) (g)).

**Run it from the Mac as one command:**

```bash
cd ~/repos/fermplot/backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

It generates `backend/generated-data/company_history_1k/` if absent (about 3 min, 70 MB,
git-ignored; it refuses to write anywhere git tracks), `rsync`s it to
`/srv/fermplot/corpus/company_history_1k/`, then starts the container-side load
**detached** under `setsid` and tails its log. Flags: `--skip-workspace` (skip the `ssh`
workspace step when it has already run), `--corpus-host-dir`, `--actor`,
`--load-timeout-hours`.

**Duration.** The load walks every run through the full ingestion pipeline one at a
time. Measured on an M-series Mac against local PostgreSQL: about 10.9 s per run, about
3 h for 1,000 runs, after about 2 min of manifest and checksum validation. The rate is
flat as the database grows, so `--limit N` costs about `N x 11 s`. A `t4g.medium` is
slower; budget 5-9 h. The load is detached and survives the `ssh` session ending;
`--load-timeout-hours` (default 12) only bounds how long the Mac follows the log.

**Watching and resuming.** The container writes
`/srv/fermplot/corpus/load-company_history_1k.log` on the host and its exit status to
`...log.status`:

```bash
ssh fermplot-alpha 'tail -f /srv/fermplot/corpus/load-company_history_1k.log'
```

Re-running `--profile company-full` is always safe: if a load is still running it
follows that one, otherwise it resumes from the `corpus_loads` ledger, skipping runs
already loaded (after re-verifying their checksums) and retrying the ones that failed.
To run the loader directly in the container, without the copy step:

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/company_history_1k/manifest.jsonl --workspace demo-lab --actor sophie'
```

Its flags: `--dry-run` (validate the manifest, every checksum, and the metric catalog;
write nothing), `--limit N` (load the first N runs and stop with the ledger `limited`, still resumable),
`--progress-every N`, `--timezone`. Exit codes: `0` loaded, `1` some runs failed and the
ledger is resumable, `2` it could not start.

Everything loaded is synthetic. Program, site, scale, organism, and product are stored
in `run_metadata`, which is where `GET /api/runs` and `/api/runs/facets` read the Runs
table's Program / Site / Scale columns from.

## Repairing a corpus loaded before absolute timestamps

A corpus loaded before the loader anchored its runs (#533) has a correct run start and
nothing else absolute: `measurements.ts_utc` is NULL, the events sit about eighteen
months earlier at the loader's old fixed epoch, and the phases have no timestamps, so
Compare warns `missing_absolute_timestamps` on every corpus series and anchoring to an
event changes nothing. Reloading costs the 3-9 h above; the backfill derives every value
from each run's own start in minutes. Preview first:

```bash
dcp exec -T backend python -m app.db.backfill_corpus_timestamps \
  --workspace demo-lab --dry-run
```

Drop `--dry-run` to write. Only runs the corpus loader created are touched, so an
operator's own uploads in the same workspace are left alone; each run commits on its
own, so an interrupted sweep keeps what it finished and is resumed by re-running; a
second run reports no work. The sweep also gives the `feed` phase an extent on corpora
generated with a zero-length one.

Confirm; all three counts must be 0:

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(*) AS measurements_without_ts
     FROM measurements m JOIN runs r ON r.id = m.run_id
    WHERE r.metadata->>'corpus_run_key' IS NOT NULL AND m.ts_utc IS NULL;
   SELECT count(*) AS events_outside_run_window
     FROM run_events e JOIN runs r ON r.id = e.run_id
    WHERE r.metadata->>'corpus_run_key' IS NOT NULL
      AND (e.event_ts_utc < r.run_start_ts_utc OR e.event_ts_utc > r.run_end_ts_utc);
   SELECT count(*) AS phases_without_extent
     FROM process_phases p JOIN runs r ON r.id = p.run_id
    WHERE r.metadata->>'corpus_run_key' IS NOT NULL
      AND (p.start_ts_utc IS NULL OR p.end_ts_utc <= p.start_ts_utc);"
```

## Rebasing a corpus that starts at load time

A corpus loaded before the loader placed it on the calendar (#547) has every run
starting at load time, so the company history occupies one morning and its completed
runs end weeks in the future. The run offsets survive only in the manifest, so the
repair reads it, recomputes the timeline the loader would compute today (day zero is
the load ledger's creation time minus the corpus's `run_start_day` spread and its
longest run), and declares that instant as each run's origin through the same
service the run API uses, which restates the measurements, phases and samples from
it (#633). Preview first:

```bash
dcp exec -T backend python -m app.db.backfill_corpus_timestamps \
  --workspace demo-lab --rebase-starts \
  --manifest /corpus/company_history_1k/manifest.jsonl --dry-run
```

Drop `--dry-run` to write. The manifest must be the one the workspace was loaded from:
the command refuses a corpus fingerprint the load ledger does not carry, and refuses to
run while the workspace holds a corpus run the manifest does not describe, because
rebasing from another generation would move the runs to plausible-looking wrong dates.
A second run reports no work.

Confirm; the corpus should span months, nothing may end after the load, and every
measurement must sit in its run's origin frame:

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(DISTINCT r.origin_ts_utc::date) AS distinct_start_days,
          min(r.origin_ts_utc), max(r.run_end_ts_utc),
          (SELECT max(created_at) FROM corpus_loads) AS load_anchor
     FROM runs r WHERE r.metadata->>'corpus_run_key' IS NOT NULL;" \
  -c "SELECT count(*) AS rows_outside_the_origin_frame
        FROM measurements m JOIN runs r ON r.id = m.run_id
       WHERE r.metadata->>'corpus_run_key' IS NOT NULL
         AND abs(m.time_hours
                 - EXTRACT(EPOCH FROM (m.ts_utc - r.origin_ts_utc)) / 3600.0) > 1e-9;"
```
