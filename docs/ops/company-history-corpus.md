# The 1,000-run company-history corpus

Optional and its own step: about 1,000 runs and 6.2 M measurements, two orders of
magnitude more than `--profile qa`, and too large for the upload endpoint. It is
generated on the Mac, copied to the box, and loaded by a command inside the backend
container reading the read-only `/corpus` bind mount that `docker-compose.prod.yml`
declares.

**Check these before loading:**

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
5. **The demo author exists.** Set `DEMO_AUTHOR_EMAIL` in the deployment environment and
   run `python -m app.db.ensure_demo_author --workspace demo-lab --credentials /tmp/demo-author.json`
   in the backend container before loading.

**Run it from the Mac as one command:**

```bash
cd ~/repos/fermplot/backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

It generates `backend/generated-data/company_history_1k/` if absent (about 3 min, 70 MB,
git-ignored; it refuses to write anywhere git tracks), `rsync`s it to
`/srv/fermplot/corpus/company_history_1k/`, then starts the container-side load
**detached** under `setsid` and tails its log. Flags: `--skip-workspace` (skip the `ssh`
workspace step when it has already run), `--corpus-host-dir`,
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
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/company_history_1k/manifest.jsonl --workspace demo-lab'
```

Its flags: `--dry-run` (validate the manifest, every checksum, the metric catalog and
the organism catalog; write nothing), `--limit N` (load the first N runs and stop with the ledger `limited`, still resumable),
`--progress-every N`, `--timezone`. Exit codes: `0` loaded, `1` some runs failed and the
ledger is resumable, `2` it could not start.

The company-history manifest holds synthetic runs. The [Public example loader](empty-database-bootstrap.md#public-example)
uses its own pinned workbook. Program, site, scale, and product are stored in
`run_metadata`, which is where `GET /api/runs` and `/api/runs/facets` read the Runs
table's Program / Site / Scale columns from. The manifest's organism string is stored
as the run's organism and strain (`docs/contracts/organisms.md`), not in `run_metadata`.
