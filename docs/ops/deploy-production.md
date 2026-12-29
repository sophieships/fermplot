# Production Deployment — `alpha.fermplot.com`

Runbook for deploying, rolling back, backing up, restoring, and monitoring the production
Docker Compose stack (`docker-compose.base.yml` + `docker-compose.prod.yml`) on
`alpha.fermplot.com` (`/srv/fermplot/deploy`).

## Stack and health checks

Five containers run under Compose: `fermplot-backend`, `fermplot-worker`,
`fermplot-frontend`, `fermplot-nginx` (bound to `127.0.0.1:8080` behind host nginx TLS +
Cloudflare Origin CA), and `fermplot-db` (PostgreSQL 16 on `/srv/fermplot/pgdata`,
`random_page_cost=1.1`). Every manual Compose command requires `--env-file .env.prod`
(and `-f docker-compose.cloudwatch.yml` whenever `.env.prod` sets `FERMPLOT_LOG_GROUP`):

```bash
alias dcp='docker compose --env-file /srv/fermplot/deploy/.env.prod -f /srv/fermplot/deploy/docker-compose.base.yml -f /srv/fermplot/deploy/docker-compose.prod.yml'
```

Verify a running stack (all five containers `Up`, backend/frontend `healthy`):

```bash
dcp ps
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/        # 200
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/api/runs # 401
# /health is at the backend app root (nginx proxies /api/ only):
docker exec fermplot-backend python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health', timeout=5).read())"
```

## Routine deploy

`scripts/ops/deploy.sh --classify <tag>` classifies a release without stopping containers:

| Kind | Meaning | Deploy command | Approval |
| --- | --- | --- | --- |
| `code-only` | Image Alembic head matches live DB revision | `scripts/ops/alpha-deploy.sh <tag>` | Agent can deploy |
| `migration` | Image carries new Alembic revision(s) | `scripts/ops/alpha-deploy.sh --allow-migration <tag>` | Owner approval required |
| `behind` | DB was migrated by a newer release | Refused; undo that migration or restore backup first | Owner approval required |
| `rebuild` | Image `DATA_GENERATION` differs from `/srv/fermplot/data-generation` | Slot rebuild via `scripts/ops/alpha-slot.sh` | Owner approval required |

From the operator workstation after merging to `main`:

```bash
make publish-images
git fetch origin main
scripts/ops/alpha-deploy.sh sha-<short>
```

Never export `IMAGE_TAG` in the shell on the deploy host; an exported value overrides
`.env.prod` and breaks pinned rollback tags.

### Slot rebuilds and first deploy

For a fresh host, run `infra/alpha/bootstrap-host.sh` to mount and prepare
`/srv/fermplot/{pgdata,backend-data,storage,corpus,deploy}` (`chown 999:999` on
`backend-data` and `storage`, `chown 70:70` mode `0700` on `pgdata`, and
`chown ubuntu:ubuntu` on `corpus` and `deploy`), configure mode-`0600` `.env.prod` from
`.env.prod.example`, and install the Cloudflare Origin CA certificate and
`docker/nginx/app-vhost.example.conf`. Bootstrap the first platform administrator with
`python -m app.db.bootstrap_admin` (use `--force-add` for lockout recovery) and the demo
viewer with `python -m app.db.ensure_demo_user`.

When `DATA_GENERATION` bumps (while alpha holds no real user accounts or manual uploads;
keep alpha access requests unapproved so alpha stays rebuildable), run a parallel slot
rebuild with `scripts/ops/alpha-slot.sh`:

1. `alpha-slot.sh prepare <tag>` then `alpha-slot.sh up` (starts an empty slot on the
   secondary port; `alpha-slot.sh` does **not** populate data or run smoke checks).
2. Populate the slot manually against `.env.next`: `bootstrap_admin`, `ensure_demo_user`,
   `adopt_canonical_units`, retained-storage capacity, corpus load, pilot-plan activation
   ([`scientific-readiness.md#pilot-plan-reactivation`](scientific-readiness.md#pilot-plan-reactivation)),
   and demo experiments/boards.
3. Verify the slot with `python -m app.db.alpha_smoke --base-url http://127.0.0.1:8081 --demo-readiness`
   before running `alpha-slot.sh swap` (`swap` checks only that a database exists; any
   writes made to the live stack while building the slot are left behind on swap).
4. Once verified live, retire the prior slot with `alpha-slot.sh finish --yes --backup <id>`.

## Rollback

- **After a slot swap:** `./scripts/ops/alpha-slot.sh rollback` restores the prior slot's
  data and image digests without pulling.
- **After a `code-only` deploy:** inspect `tail -n 5 ~/.config/fermplot/alpha-deploys.log`
  and run `scripts/ops/alpha-deploy.sh <previous-sha-tag>`.
- **After a `migration` deploy:** rolling code back does not downgrade the schema. From
  the workstation, run `scripts/ops/alpha-deploy.sh --undo --allow-migration <previous-tag>`
  (which stages Compose files and drives `scripts/ops/undo-migration.sh --yes` on the host;
  bare `undo-migration.sh` only previews). Any writes made after the pre-migration copy
  stay in `<database>_failed_<time>` and subsequent computed results lose retained inputs.
  If no pre-migration copy exists, restore from an S3 backup below.

## Backups and restore

`scripts/ops/pg-backup-to-s3.sh` runs nightly via root cron (`09:41 UTC`) and pipes
`pg_dump | gzip | aws s3 cp -` to `s3://fermplot-backups-<aws-account-id>/alpha/<date>.sql.gz`
(35-day S3 lifecycle retention, logged to `/var/log/fermplot-backup.log`). After verifying
the upload, it publishes CloudWatch metric `backup_succeeded=1` (`fermplot/capacity`,
`Prefix=alpha`); `fermplot-backup-missed` alarms after 26 hours without a heartbeat.

**Backup limits:** SQL dumps exclude uploaded files and retained inputs (restore files
separately), and a backup killed mid-dump can still upload a truncated object that passes
`gzip -t` and restores silently — confirm a completed run in `/var/log/fermplot-backup.log`
before trusting a backup key.

The host instance profile has write-only S3 access (`s3:PutObject`, `s3:ListBucket` only)
so a compromised host cannot read backup history. Rehearse restores from the operator
workstation at least quarterly and before any non-trivial migration:

```bash
./scripts/ops/pg-restore-rehearsal.sh
```

**Destructive production restore** (stop writers, rename current DB to `fermplot_failed`,
load a verified dump copied from the workstation into an empty `fermplot` DB, and restart
with the CloudWatch overlay only if the load succeeds):

```bash
set -o pipefail
cd /srv/fermplot/deploy
dcp stop backend worker frontend nginx
# From workstation: scp <dump>.sql.gz fermplot-alpha:/tmp/
dcp exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1 \
  -c 'ALTER DATABASE fermplot RENAME TO fermplot_failed'
dcp exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1 \
  -c 'CREATE DATABASE fermplot OWNER fermplot'
gzip -dc /tmp/<dump>.sql.gz | dcp exec -T db psql -U fermplot -d fermplot -v ON_ERROR_STOP=1 \
  && dcp -f /srv/fermplot/deploy/docker-compose.cloudwatch.yml up -d
```

(Omit `-f /srv/fermplot/deploy/docker-compose.cloudwatch.yml` only when `.env.prod` leaves
`FERMPLOT_LOG_GROUP` unset.) Verify health checks before running `DROP DATABASE fermplot_failed`.
If `gzip | psql` fails partway through, do **not** rerun the rename — run
`DROP DATABASE fermplot`, then recreate and reload `fermplot` so `fermplot_failed` stays
intact.

### Generic self-hosted backup and restore

Sites running Docker Compose without AWS S3 need two backups: PostgreSQL and the file
storage directory mounted at `/app/storage` (which holds `UPLOAD_STORAGE_DIR`, defaulting
to `/app/storage/uploads`, and sibling lock files).

```bash
set -euo pipefail
# 1. Database dump (fail on non-zero pg_dump exit; verify archive before publishing)
dcp exec -T db pg_dump -U "${POSTGRES_USER:-fermplot}" -d "${POSTGRES_DB:-fermplot}" \
  | gzip > fermplot-db.sql.gz.tmp
gzip -t fermplot-db.sql.gz.tmp
mv fermplot-db.sql.gz.tmp fermplot-db.sql.gz

# 2. Uploaded and retained files (back up the /app/storage host bind or fermplot_storage volume)
tar -czf fermplot-storage.tar.gz -C "${FERMPLOT_DATA_ROOT:-/srv/fermplot}" storage
```

Keep both archives together and copy them off-host. Before relying on a backup, rehearse a
restore into a disposable PostgreSQL 16 database with `psql -v ON_ERROR_STOP=1`, confirm
`alembic_version` and expected row counts load without errors, and verify the storage
archive extracts cleanly with ownership readable by uid `999` (`backend` and `worker`). To
restore a self-hosted stack, stop `backend`, `worker`, `frontend`, and `nginx`, restore the
storage directory and PostgreSQL database using the rename-and-reload sequence above, then
start the stack and verify `/health` and `/api/runs`.

## Logs

When `.env.prod` sets `FERMPLOT_LOG_GROUP=fermplot-alpha`, `deploy.sh` and `alpha-slot.sh`
attach `docker-compose.cloudwatch.yml`, sending structured JSON logs (`LOG_FORMAT=json`:
`time`, `level`, `logger`, `message`, `request_id`, plus `method`/`path`/`status`/`duration_ms`
on HTTP lines) to CloudWatch in `us-east-1` with 30-day retention (host nginx logs rotate
for 14 days). Never log request bodies, passwords, cookies, tokens, or email addresses.

```bash
aws logs tail fermplot-alpha --region us-east-1 --since 1h --follow
aws logs tail fermplot-alpha --region us-east-1 --since 1d --log-stream-names fermplot-worker
```

The `app-errors` metric filter counts `ERROR` lines from `app.*` and unhandled ASGI
exceptions and triggers the `fermplot-app-errors` alarm. Manual `docker compose up` must
include `-f docker-compose.cloudwatch.yml` or containers revert to local Docker logs.

## Image space

`deploy.sh` checks free disk space before pulling and prunes unused fermPlot image tags
after a healthy deploy (keeping the two newest releases plus images referenced by
containers or rollback slots). When `fermplot-root-disk-low` fires (`< 3 GiB` free on
`/`), inspect `df -h /` and `docker system df`. **Never run `docker system prune --volumes`.**

## Access requests, mail, and audit partitions

- Public sign-ups (`/request-access`) notify `ACCESS_REQUEST_NOTIFY_TO` via Amazon SES
  (`EMAIL_BACKEND=ses`, configuration set `fermplot-beta` reporting bounces/complaints).
  Approve only in `/admin/access-requests` (never via GET email links). On approval,
  `DEMO_WORKSPACE_SLUG` grants viewer access to the example workspace and
  `RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` grants the workspace's retained-storage
  allowance once deployment capacity is configured.
- `audit_logs` is partitioned by `event_time` with a default partition (`audit_logs_default`)
  catching all rows from 2026-09 onward; no monthly partition maintenance is needed.
