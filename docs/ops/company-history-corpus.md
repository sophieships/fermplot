# The 1,000-run company-history corpus

Loading this corpus is a separate, optional step. The corpus contains about 1,000
runs and 6.2 M readings, two orders of magnitude more than `--profile qa`.
It is too large for the upload endpoint. The Mac generates the corpus and
copies it to the box. A command in the backend container loads it from the
read-only `/corpus` bind mount that `docker-compose.prod.yml` declares.

**Check these before loading:**

1. Check the free space on the data volume.

   ```bash
   ssh fermplot-alpha 'df -h /srv/fermplot'
   ```

PostgreSQL grows by about 10-11 GB for the full 1,000 runs, or about 11 MB per run.
That includes measurements, their raw and normalized forms, and their indexes.
Allow about 70 MB more for the corpus on the host and 70 MB for retained upload
copies under `/srv/fermplot/storage/uploads`. The 40 GB data volume also holds the
`alpha_studies` corpus and the retained-storage floor and allowance. See
[empty-database-bootstrap.md](empty-database-bootstrap.md).

2. Grow the EBS volume ([deploy-production.md](deploy-production.md) (g)) or
   load a subset with `--limit`.

3. Verify that the workspace exists and is active.

Step (e) of [deploy-production.md](deploy-production.md) already ran
`app.db.ensure_demo_workspace` to set up the workspace. The loader refuses an
archived or quarantined workspace.

4. Verify the metric catalog with step 1 of [metric-catalog.md](metric-catalog.md).

The container seeds the [metric catalog](metric-catalog.md) at startup. The loader
resolves every corpus column to a metric before writing. If the catalog is empty,
the loader refuses and names the seed command.

On the first `up`, Compose creates `/srv/fermplot/corpus` with root as owner.
The `rsync` command cannot write to it in that state.

5. Ensure the corpus staging directory exists and `ubuntu` can write to it.

   ```bash
   ssh fermplot-alpha 'sudo mkdir -p /srv/fermplot/corpus && sudo chown ubuntu:ubuntu /srv/fermplot/corpus && ls -ld /srv/fermplot/corpus'
   ```

The container only reads the directory (`:ro`). The box has the mount and command
only after a sync of the current `docker-compose.prod.yml` and recreation of the
backend container. Use `up -d` with an image that contains `app.db.load_demo_corpus`.
A running container never gains a volume. An ordinary deploy does both
([deploy-production.md](deploy-production.md) (g)).

6. Set `DEMO_AUTHOR_EMAIL` in the deployment environment.

7. Run `python -m app.db.ensure_demo_author --workspace demo-lab --credentials /tmp/demo-author.json`
   in the backend container before loading.

**Run it from the Mac as one command:**

```bash
cd ~/repos/fermplot/backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

The command generates `backend/generated-data/company_history_1k/` if the directory
does not exist. Generation takes about 3 min and produces 70 MB. Git ignores the
generated files, and the command refuses to write anywhere Git tracks.

The command uses `rsync` to copy the corpus to `/srv/fermplot/corpus/company_history_1k/`.
It then starts the load in the container, **detached** under `setsid`, and follows
its log.

Use `--skip-workspace` to skip the `ssh` workspace step if it already ran.
The command also takes `--corpus-host-dir` and `--load-timeout-hours`.

**Duration.** The loader runs the full ingestion pipeline for one run at a time.
On an M-series Mac with local PostgreSQL, the load took about 10.9 s per run, or
about 3 h for 1,000 runs. Manifest and checksum validation took about 2 min before
the load.

The rate stays constant as the database grows, so `--limit N` takes about
`N x 11 s`. A `t4g.medium` is slower. Allow 5-9 h.

The detached load continues after the `ssh` session ends. The
`--load-timeout-hours` option (default 12) limits only how long the Mac follows
the log.

**Watching and resuming.** The container writes
`/srv/fermplot/corpus/load-company_history_1k.log` on the host and writes its exit
status to `...log.status`.

```bash
ssh fermplot-alpha 'tail -f /srv/fermplot/corpus/load-company_history_1k.log'
```

It is always safe to rerun `--profile company-full`. If a load is still running,
the command follows it. Otherwise the command resumes from the `corpus_loads`
records. The loader checks the checksums again before skipping runs it already
loaded. It retries failed runs.

To run the loader directly in the container, without the copy step:

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/company_history_1k/manifest.jsonl --workspace demo-lab'
```

- `--dry-run` validates the manifest, every checksum, the metric catalog and the
  organism catalog. It writes nothing.
- `--limit N` loads the first N runs and stops with the load record at `limited`.
  The load remains resumable.
- The loader also takes `--progress-every N` and `--timezone`.

Exit code `0` means the loader finished loading. Exit code `1` means some runs
failed and the load remains resumable. Exit code `2` means the loader could not start.

The company-history manifest holds synthetic runs. The
[Public example loader](empty-database-bootstrap.md#public-example) uses its own
pinned workbook. The corpus loader stores program, site, scale and product in
`run_metadata`. The `GET /api/runs` and `/api/runs/facets` endpoints read the
Runs table's Program / Site / Scale columns from there. The loader uses the manifest's
organism string to set the run's organism and strain
(`docs/contracts/metric-identity.md`), outside `run_metadata`.
