# Alpha Deployment — `alpha.fermplot.com`

A single-user prototype of current `main` on its own EC2 instance, with beta left
running beside it for comparison. `docs/ops/deploy-production.md` remains the deploy
authority; this file lists only what differs for alpha and the steps a fresh database
needs before Experiments and Results work. Section letters in parentheses refer to that
runbook.

Status: drafted 2026-09-19 from a review of `main` at `ec3137c3`. Steps 5–8 were run on
the Mac local stack on 2026-09-11/13 (`~/.local/state/fermplot-alpha-corpus-20260911/local-stack.md`).
Steps 8–9 have not been run against a remote host; expect to correct them on first use.

## Why a separate instance

The beta box cannot hold a second stack without compose changes:

- Beta's compose project is `deploy` (its directory name). A second directory named
  `deploy` is the same project, and `up -d` there recreates beta's containers.
- `docker-compose.base.yml` and `docker-compose.prod.yml` set fixed `container_name`s,
  and `docker-compose.prod.yml` publishes `127.0.0.1:8080`. Beta holds all of them.
- `/srv/fermplot` on the beta box has 4.5 GB free. The alpha database needs about 3 GB
  and every response attempt reserves 2 GiB of retained storage up front.
- 3.8 GB RAM with no swap already serves beta's 13 GB database from page cache.

On its own instance alpha uses the compose files unchanged.

## 0. Before publishing images: pin beta

`make publish-images` from a clean `main` moves `:latest`. Beta's `.env.prod` has
`IMAGE_TAG=` empty, which resolves to `:latest`, and the backend entrypoint runs
`alembic upgrade head`. The next `pull && up -d` on beta would take its database from
revision 0001 to head.

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
sed -i 's/^IMAGE_TAG=.*/IMAGE_TAG=sha-7b170d3/' .env.prod
grep -n '^IMAGE_TAG' .env.prod
```

`sha-7b170d3` exists in GHCR for both images with the digests beta runs (checked
2026-09-19). Do not run `up -d` on beta afterwards; the pin only has to be in place
before the next pull.

Then publish `main` per (c) and note the `sha-<short>` tag it prints.

## 1. Instance

| Thing | Value |
| --- | --- |
| Type | `t4g.medium` or larger, arm64, same AMI family as beta |
| Root volume | 20 GB gp3 |
| Data volume | 40 GB gp3, ext4, `/etc/fstab` by UUID with `nofail`, mounted at `/srv/fermplot` |
| Security group | 22 from the operator address; 443 from Cloudflare ranges only |
| IAM | instance profile with `s3:PutObject` and `s3:ListBucket` on `s3://fermplot-backups-695259538164` |
| Elastic IP | new; do not move beta's |
| ssh alias | `fermplot-alpha` in `~/.ssh/config` |

Install Docker, the Compose plugin, nginx and `aws-cli` as in (b). Create the data
directories with the ownership commands in (b) "Data directory ownership", replacing the
ssh alias.

## 2. DNS, certificate, vhost

`alpha.fermplot.com` currently resolves through a proxied Cloudflare record to the beta
box and shows the beta app through its default vhost. Replace that with an A record for
the new elastic IP, proxied, zone mode Full (strict).

Issue a Cloudflare Origin CA certificate that covers `alpha.fermplot.com` and install it
as in (f). Copy `docker/nginx/app-vhost.example.conf` to
`/etc/nginx/sites-available/alpha.fermplot.com` and replace every `beta.fermplot.com`
with `alpha.fermplot.com`; the upstream stays `127.0.0.1:8080`.

Optional, because nobody else needs an account: a Cloudflare rate-limit rule on
`/api/auth/request-access`.

## 3. Deploy directory and `.env.prod`

GHCR login and the `rsync --relative` of the compose files are (d) steps 1–2 with the
alpha alias. Create `.env.prod` from `.env.prod.example` as in (d) step 3, with these
values different from beta's:

```dotenv
COMPOSE_PROJECT_NAME=fermplot-alpha
IMAGE_TAG=sha-<short>                 # the tag published in step 0; never blank on alpha
PUBLIC_APP_URL=https://alpha.fermplot.com
ALLOWED_ORIGINS=https://alpha.fermplot.com
JWT_SECRET=<new 32+ character secret; do not reuse beta's>
POSTGRES_PASSWORD=<new>
JWT_ACCESS_TTL_SECONDS=3600           # fewer refresh rotations while #740 is open
RATE_LIMIT_ACCESS_REQUEST=1/minute
FEATURE_PLANNING_ENABLED=true
FEATURE_RESPONSES_ENABLED=true
FEATURE_ARTIFACTS_ENABLED=true
FEATURE_REPORTS_ENABLED=true
FEATURE_AGENT_ACCESS_ENABLED=true
FEATURE_SCREENING_ENABLED=true
```

`DATABASE_URL` and `MIGRATION_DATABASE_URL` must carry the new password. A wrong
`ALLOWED_ORIGINS` refuses every state-changing request, including the study adapter's,
which sends `Origin: <base-url>`.

Alpha enables all six capabilities (`docs/ops/workbench-capabilities.md`). The image must
include the change that removed the capability allowlist; an older image exits at startup
with `Capabilities are unavailable in this build`. Artifacts, boards, templates and
screening run inside the default six containers. Reports publish with the flag alone; PDF
and HTML export needs the Compose `exports` profile and its Chromium image, which alpha
leaves off at first, so export requests stay queued. Mint agent credentials with short
lifetimes.

## 4. Start, health, first administrator

Pull and start as in (d) step 4, health checks as in (d) step 5. A fresh database
migrates from empty to head in the backend entrypoint; CI exercises that path. The
entrypoint also seeds the metric catalogue, so (n) does not apply.

Create the administrator as in (e), naming the workspace:

```bash
ssh -t fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml exec backend \
  python -m app.db.bootstrap_admin --workspace-slug alpha-studies --workspace-name "Alpha Studies"'
```

Create the current month's `audit_logs` partition as in (j).

## 5. Canonical units

The metric seed does not set canonical units. Without them the pilot plan in step 7
does not validate.

```bash
fp() { docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml "$@"; }
docker cp canonical-unit-plan-20260905.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.adopt_canonical_units --plan /tmp/canonical-unit-plan-20260905.json --actor "Sophie"
fp exec backend python -m app.db.adopt_canonical_units --plan /tmp/canonical-unit-plan-20260905.json --actor "Sophie" --apply
```

The plan file is `docs/ops/canonical-unit-plan-20260905.json`; `scp` it to the box first.
The first command is the preview. The commands need the owner DSN; if the container's
`DATABASE_URL` is the restricted application role, pass
`-e DATABASE_URL="$MIGRATION_DATABASE_URL"` to `exec`.

## 6. Retained storage

With responses enabled, every upload and every corpus load refuses with
`retained_capacity_unconfigured` until a capacity plan is applied for the workspace.

```bash
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> --output /tmp/retained-measure
```

Fill `minimum_free_bytes`, `retained_limit_bytes` and `rationale` in the generated plan
(`docs/ops/retained-storage.md`), then:

```bash
fp exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> \
  --apply /tmp/retained-plan.json --expected-digest <PLAN_DIGEST> \
  --actor "Sophie" --reason "Alpha prototype"
```

Values used locally: floor 3 GiB, workspace allowance 8 GiB. The floor can never be
lowered once applied. Each response attempt reserves 2 GiB and two run concurrently, so
an allowance under about 5 GiB refuses the first recompute with `storage_refused`.

## 7. Pilot catalogue plan

Response previews and recomputes refuse with `pilot_plan_inactive` until a reviewed plan
is registered and activated (`docs/ops/pilot-catalogue.md`). A plan is bound to the
catalogue digest: the all-metrics plan written on 2026-09-11
(`~/.local/state/fermplot-alpha-corpus-20260911/pilot-plan-all-metrics.json`) predates
revision 0037's rate units, so inspect the catalogue on alpha and regenerate the plan
against its digest rather than reusing the file.

```bash
fp exec backend python -m app.db.pilot_catalogue                       # snapshot and digest
docker cp pilot-plan.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "Sophie"
```

Rate-type responses also need #850.

Any later image whose metric catalogue differs stales the registration and withholds
every series ingested under the old catalogue (#858). After such a deploy: regenerate,
register and activate the plan, then run the repair in `docs/ops/scientific-readiness.md`.

## 8. Corpus

Generate on the Mac from the same commit as the deployed image, after the synth changes
in flight have merged:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
rsync -av generated-data/alpha_studies/ fermplot-alpha:/srv/fermplot/corpus/alpha_studies/
```

Load inside the backend container, dry run first, detached because it takes hours
(180 runs took about three hours on the Mac; CHO runs are the slow ones):

```bash
fp exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" --dry-run
nohup docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --actor "Sophie" > ~/load-alpha-studies.log 2>&1 &
```

Watch `df -h /srv/fermplot` during the load.

## 9. Studies

From the Mac, against the public URL, with a credentials file holding the administrator
login (mode 600, outside the repository):

```bash
cd backend
uv run python -m app.db.adapt_demo_studies --base-url https://alpha.fermplot.com \
  --credentials /private/operator/alpha-login.json --workspace alpha-studies \
  --studies generated-data/alpha_studies/studies.json --output /private/operator/alpha-study-plan.json
```

Review the plan, then repeat with `--apply --journal /private/operator/alpha-study-journal.json`.
The adapter's user agent is `fermplot-alpha-study-adapter/1`. Whether Cloudflare
challenges it is unverified; if it does, add a WAF skip rule for the operator address or
run the adapter on the box against `http://127.0.0.1:8080` with a matching
`ALLOWED_ORIGINS` entry.

Expected result from the local run: nine studies, 370 response cells, none unresolved.

## 10. Backups

`scripts/ops/pg-backup-to-s3.sh` defaults to prefix `beta`. On the alpha box:

```cron
41 9 * * * FERMPLOT_DEPLOY_DIR=/srv/fermplot/deploy FERMPLOT_BACKUP_PREFIX=alpha /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh
```

## 11. Acceptance

- Sign in; the workspace picker shows Alpha Studies.
- A run from each organism family draws its chart panels; the Data tab shows no
  `unit evidence unreviewed` notice.
- Compare three runs; event bands draw (#856).
- A designed study opens; the Results table, summary plot and design matrix fill.
- Run header → Export bundle downloads (fails on any build without the
  `_keyset_rows` fix).
- Upload one small CSV and open the resulting run.

## Retiring beta

When the comparison is finished: take a final backup per (i), stop the stack, snapshot
the data volume, then stop the instance. Keep the elastic IP and the `beta` DNS record
until the snapshot is confirmed restorable. Remove the alpha fall-through only after
step 2 has replaced it.
