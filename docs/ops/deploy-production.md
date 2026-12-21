# Production Deployment — `alpha.fermplot.com`

This guide governs FermPlot's one deployment, `alpha.fermplot.com`.
`docker/README.md` covers local Docker only. The host and AWS details come from the
2026-09-23 verification. When a command needs a value that changes, this guide names
the value. Copy and paste all other commands.

`<aws-account-id>` is the AWS account number.
`aws sts get-caller-identity --query Account --output text` prints it. `<alpha-origin-ip>`
is the Elastic IP. After the `terraform init` in (b), `terraform output -raw public_ip` in
`infra/alpha/` prints it. The service topology follows the current Compose files.
Recheck the host details before a maintenance window.

Other docs refer to section letters (a)-(m). Keep those letters. The
[metric catalog](metric-catalog.md), the [company-history corpus](company-history-corpus.md)
and [rebuilding alpha in a slot](empty-database-bootstrap.md) have their own files.

---

## (a) Topology

AWS hosts alpha, stores its backups and logs, and sends its email. GitHub Pages hosts
the landing site. Cloudflare carries traffic to both sites. If these providers or the
data they handle change, update the [privacy notice](https://fermplot.com/privacy).

```
                    browser
                       |  https
                       v
        +------------------------------+
        |  Cloudflare (zone fermplot.com)  proxied / orange cloud
        |  SSL/TLS mode: Full (strict)     |
        +------------------------------+
                       |  https, origin cert, CF-Connecting-IP
                       v
  EC2 i-0529101d9d28d56be  (t4g.medium, arm64, us-west-1)
  EIP <alpha-origin-ip>
        +--------------------------------------------------------+
        | host nginx (systemd, apt)                              |
        |   alpha.fermplot.com :443 <- docker/nginx/app-vhost... |
        |     ssl_certificate /etc/ssl/cloudflare/fermplot.pem   |
        |     real_ip_header CF-Connecting-IP                    |
        |     proxy_pass -> 127.0.0.1:8080                       |
        +---------------------------|----------------------------+
                                    | 127.0.0.1:8080
        +---------------------------v----------------------------+
        | docker compose, /srv/fermplot/deploy                   |
        |   project fermplot-alpha                               |
        |   fermplot-nginx   (nginx:alpine)  :80 in-network      |
        |        |  /  -> frontend:3000                          |
        |        |  /api/ -> backend:8000                        |
        |   fermplot-frontend (ghcr.io/.../fermplot/frontend)     |
        |   fermplot-backend  (ghcr.io/.../fermplot/backend)      |
        |   fermplot-worker   (same backend image)               |
        |   fermplot-db       (postgres:16-alpine)               |
        +---------------------------|----------------------------+
                                    | bind mounts
        +---------------------------v----------------------------+
        | EBS gp3 40 GB data volume -> /srv/fermplot             |
        |   pgdata/  storage/uploads/  backend-data/  deploy/    |
        |   corpus/                                              |
        +--------------------------------------------------------+
                                    | nightly pg_dump, instance profile
                                    v
              s3://fermplot-backups-<aws-account-id>/alpha/
```

The stack has seven services. `FEATURE_REPORTS_ENABLED` enables reports; see the
[capability gates](workbench-capabilities.md).

The publish workflow builds the images on GitHub-hosted runners and pushes them to GHCR.
The host only pulls images. No other machine builds or pushes a release image.

Access:

```bash
ssh fermplot-alpha           # user ubuntu, key <ssh-key>
```

`ubuntu` is in the `docker` group, so `docker` needs no `sudo`.

---

## (b) One-time host prep

Already on the box; do not redo:

- nginx from apt, run by systemd.
- Docker with the Compose plugin.
- `aws-cli`.

| Thing | Value |
| --- | --- |
| Instance | `i-0529101d9d28d56be`, `t4g.medium` (arm64, about 3.8 GB RAM), us-west-1, key pair `fermplot-alpha` |
| Elastic IP | `<alpha-origin-ip>`, associated with the instance |
| Security group | `fermplot-alpha` |
| Root volume | gp3 20 GB |
| Data volume | gp3 40 GB, ext4, in `/etc/fstab` by UUID with `nofail`, mounted at `/srv/fermplot` |
| S3 bucket | `s3://fermplot-backups-<aws-account-id>`, us-east-1, versioning on, SSE-S3, block public access, lifecycle: current 28d / noncurrent 7d |
| IAM | role `fermplot-alpha-backup`, attached as the instance profile; no AWS keys on the box. Inline policies: `s3:PutObject` and `s3:ListBucket` on that bucket's `alpha/` prefix; `ses:SendEmail` as `noreply@fermplot.com` on the us-east-1 `fermplot.com` identity and `fermplot-beta` configuration set; `cloudwatch:PutMetricData` in namespace `fermplot/capacity` in any region, used by the capacity metrics and the backup heartbeat (added by hand, not in Terraform) |
| DNS | `alpha.fermplot.com` A -> `<alpha-origin-ip>`, **proxied** (orange cloud), Cloudflare zone `fermplot.com`; `beta.fermplot.com` is a Cloudflare 301 redirect to it |

`nofail` is required. A detached data volume prevents the host from booting far enough
for SSH without this setting. A drop-in from `infra/alpha/bootstrap-host.sh` sets
`RequiresMountsFor=/srv/fermplot` on `docker.service`. If the host boots without the
volume, Docker fails with `Dependency failed` and starts no containers. Once you attach
the volume, `sudo systemctl start docker` mounts it and starts the stack.

Without the CloudWatch overlay, each service keeps three 10 MB `json-file` logs on the
root volume. Alpha's container logs are in [CloudWatch](logs.md#read-the-logs).

The frontend and worker use internal networks. The worker reaches Postgres on its
internal network and uses the shared storage mount for input and output files.
`make ci-compose` checks the network memberships and shared mount. The backend uses
the instance role for SES and downloads the public example during bootstrap.
With the optional CloudWatch logging overlay, Docker sends the worker's logs from
the host.

The instance, volumes, EIP, security group, role, SES and backup policies and the DNS
record are Terraform in `infra/alpha/`. State is local and outside the repository at
`~/.local/state/fermplot-alpha-infra/terraform.tfstate`; losing it orphans the resources.
`terraform.tfvars` is git-ignored and lives beside the state:

```bash
cd infra/alpha
cat > ~/.local/state/fermplot-alpha-infra/terraform.tfvars <<EOF
operator_cidr  = "<your address>/32"
ssh_public_key = "$(ssh-keygen -y -f <ssh-key>)"
dns_cutover    = true
gcp_origin_ipv4 = null
EOF
terraform init -backend-config="path=$HOME/.local/state/fermplot-alpha-infra/terraform.tfstate"
terraform plan -var-file=$HOME/.local/state/fermplot-alpha-infra/terraform.tfvars
```

AWS credentials and `CLOUDFLARE_API_TOKEN` come from the environment. Read the plan
before any apply: for an existing host it should list only the change you made.

### Data directory ownership

Compose bind-mounts the data directories into containers that run without root
privileges. A container cannot change the owner of its own mount. Run these commands
once on the host.

```bash
ssh fermplot-alpha 'sudo mkdir -p /srv/fermplot/{pgdata,storage/uploads,backend-data,deploy,corpus} \
  && sudo chown 999:999 /srv/fermplot/storage /srv/fermplot/storage/uploads /srv/fermplot/backend-data \
  && sudo chown 70:70   /srv/fermplot/pgdata \
  && sudo chmod 700     /srv/fermplot/pgdata \
  && sudo chown ubuntu:ubuntu /srv/fermplot/corpus \
  && ls -ln /srv/fermplot'
```

- `999:999` is `appuser:appgroup` in the backend image (`docker/backend/Dockerfile`
  creates them with `--system`). Confirm for a given image with
  `docker run --rm --entrypoint id ghcr.io/sophieships/fermplot/backend:latest`.
  Wrong ownership on `storage`, `storage/uploads` or `backend-data` makes the first
  upload fail with `EACCES`. The mount is `storage`, which contains `storage/uploads`.
  FermPlot creates the retained-file exclusion locks beside `uploads`
  (`docs/ops/retained-storage.md`). The parent must be writable too.
- `70:70` is `postgres` in `postgres:16-alpine`. That image's entrypoint chowns
  `PGDATA` itself, so this line is a precaution only.
- Compose bind-mounts `corpus` **read-only** at `/corpus`, so the container user does not
  matter. `ubuntu` must own the directory because the [corpus load](company-history-corpus.md)
  uses `rsync` to copy files into it over `ssh`. If the directory is missing, Compose
  creates it with root as the owner on the first `up`. The stack starts either way.
  The copy fails until you change the owner.

### Capacity metrics

The box runs the CloudWatch agent with
`/opt/aws/amazon-cloudwatch-agent/etc/fermplot-capacity.json`. It publishes
`mem_available_percent` and `swap_used_percent` every five minutes in the
`fermplot/capacity` namespace, dimensioned by `InstanceId`, and starts on boot. The
`fermplot-alpha-backup` role's `fermplot-cloudwatch-capacity-metric` inline policy allows
`cloudwatch:PutMetricData` only in that namespace. Read this memory history alongside
the standard `AWS/EC2` CPU and credit metrics before reducing the instance size.

### Logs

Alpha sends every container's log to CloudWatch Logs; see [logs.md](logs.md).

---

## (c) Publishing images

```bash
make publish-images
```

`make publish-images` dispatches `.github/workflows/publish-images.yml` on `main` for the
head of `main` and prints the run URL. `PUBLISH_SHA=<full sha>` publishes an older
commit on `main` instead. Without `make`:

```bash
gh workflow run publish-images.yml -R sophieships/fermplot --ref main -f sha=<full sha>
```

The workflow refuses a commit that is not on `main`. Every publish also requires a
successful `ci.yml` run on `main` (push or dispatch) or a successful merge train status
for that exact commit. The tag is `sha-` and the first nine characters of the commit.

Each image builds for `linux/amd64` on `ubuntu-24.04` and for `linux/arm64` on
`ubuntu-24.04-arm`, both natively. Each leg pushes by digest, and the last job joins the
two into one multi-arch tag. That job adds a build provenance attestation to each new
image and writes both digests to the run summary.
The build jobs and that last job run in the `release` environment. They push with the
run's `GITHUB_TOKEN`, so no machine stores a registry push credential.

`:latest` moves only after both release tags are available, and only when the commit
is the head of `main`. The release packages are `ghcr.io/sophieships/fermplot/backend`
and `ghcr.io/sophieships/fermplot/frontend`. Each architecture reads and writes its own
registry cache, `buildcache-amd64` or `buildcache-arm64`, in the private
`ghcr.io/sophieships/fermplot-backend` and `ghcr.io/sophieships/fermplot-frontend`
packages.

**A published `sha-<short>` tag never moves.** Before it builds an image, the workflow
asks the registry for that image's `sha-<short>` tag:

- The registry has the tag: the workflow neither builds nor pushes the image. The run
  summary shows its digest.
- The registry answers that it has no such tag: the workflow builds and pushes the
  image, and the run summary shows the new digest.
- Any other answer: the workflow stops before it builds.

To replace a bad image, merge a fix and publish the new commit. Do not delete a tag to
publish it again. A rebuild gives a new digest, and the deploy log and the slot records
name the old one.

If a run fails after it publishes one image, run the workflow again for the same commit.
It keeps each image whose tag exists and builds only the missing one. Deploy only after
a run whose summary shows both digests.

The frontend image holds no settings, so one image serves every deployment. The browser
asks the backend for the auth mode. Production uses `jwt`, the default when
`AUTH_MODE` is unset.

Verify that both architectures are present:

```bash
docker manifest inspect ghcr.io/sophieships/fermplot/backend:latest | grep architecture
docker manifest inspect ghcr.io/sophieships/fermplot/frontend:latest | grep architecture
```

The workflow attests an image that it builds for main's head. The attestation names
the commit that started the run. For that reason, the workflow skips attestation for
an image that it builds for an older commit (`PUBLISH_SHA`). Verify the attestation
for an image of main's head.

```bash
gh attestation verify oci://ghcr.io/sophieships/fermplot/backend:sha-<short> -R sophieships/fermplot
```

---

## (d) First deploy

### 1. Registry access

Both release packages are public, so the deploy host pulls the images anonymously and
needs no registry login. See [registry access](host-maintenance.md#registry-access).

### 2. Sync the deploy directory

From the repo root on the Mac. These are the only files the box needs:

```bash
cd <your fermplot checkout>
rsync -av --relative \
  ./docker-compose.base.yml \
  ./docker-compose.prod.yml \
  ./docker/nginx/nginx.conf.template \
  ./docker/nginx/entrypoint.sh \
  ./docker/nginx/maintenance.html \
  ./scripts/ops/pg-backup-to-s3.sh \
  ./scripts/ops/stuck-states-to-cloudwatch.sh \
  ./scripts/ops/stuck_states_metrics.py \
  ./scripts/ops/deploy.sh \
  ./scripts/ops/deploy-lock.sh \
  ./scripts/ops/stale-images.sh \
  ./scripts/ops/detached.sh \
  ./scripts/ops/undo-migration.sh \
  ./scripts/ops/alpha-slot.sh \
  fermplot-alpha:/srv/fermplot/deploy/
```

`--relative` preserves `docker/nginx/...` and `scripts/ops/...` under the destination.
The compose file bind-mounts the nginx files by relative path. If you copy the files
without their directories, the nginx container starts without a configuration.

After the first deploy, `scripts/ops/alpha-deploy.sh` (g) syncs the same files on every
deploy, from the commit of the tag it deploys.

The Compose nginx reads its template only at startup. A change to a bind-mounted file
does not cause `up -d` to recreate a container. After a sync changes `docker/nginx/*`, run
`docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml restart nginx`
on the host.

Recreating `backend` or `frontend` needs no nginx restart. The template makes nginx
resolve both names through Docker's DNS every 10 s. If a container gets a new address,
nginx reaches it within that window. `scripts/ops/nginx-reresolve-rehearsal.sh` checks
this with Docker on a workstation.

The production stack runs one API process and one worker from the same
backend image. The worker waits for the API health check, so the entrypoint has applied
migrations and readiness checks before it claims jobs. The API and worker bind the same `/srv/fermplot/storage` parent at `/app/storage`, with
uploads under it. Default connection ceilings are 10 for the API and 3 for the worker;
the worker's job threads add eighteen unpooled connections. `make ci-compose` renders the production overlays and enforces the shared
image, storage mount, worker command,
and connection budget, including the 20-connection operator and maintenance reserve.

### 3. `.env.prod`

Create the file once on the host with mode 600. Never commit it or copy it off the host.

```bash
ssh fermplot-alpha
cd /srv/fermplot/deploy
# .env.prod.example is not synced; paste it, or scp it once and edit in place.
umask 077
openssl rand -base64 48   # -> JWT_SECRET
openssl rand -base64 48   # -> POSTGRES_PASSWORD (and the app-role password)
nano .env.prod
chmod 600 .env.prod
```

Required values beyond the example's defaults:

```ini
FERMPLOT_DATA_ROOT=/srv/fermplot
ENV=production
AUTH_MODE=jwt
JWT_SECRET=<openssl rand -base64 48>
COMPOSE_PROJECT_NAME=fermplot-alpha
PUBLIC_APP_URL=https://alpha.fermplot.com
ALLOWED_ORIGINS=https://alpha.fermplot.com
PRIVACY_NOTICE_URL=https://fermplot.com/privacy
IMAGE_TAG=sha-<short>
DEMO_USER_EMAIL=demo@fermplot.com
EMAIL_BACKEND=ses
AWS_REGION=us-east-1
JWT_ACCESS_TTL_SECONDS=3600
RATE_LIMIT_ACCESS_REQUEST=1/minute

FEATURE_ARTIFACTS_ENABLED=true
FEATURE_REPORTS_ENABLED=true
FEATURE_AGENT_ACCESS_ENABLED=true

POSTGRES_DB=fermplot
POSTGRES_USER=fermplot
POSTGRES_PASSWORD=<owner password>

DATABASE_URL=postgresql+psycopg://fermplot_app:<app password>@db:5432/fermplot
MIGRATION_DATABASE_URL=postgresql+psycopg://fermplot:<owner password>@db:5432/fermplot

UPLOAD_STORAGE_DIR=/app/storage/uploads
RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592
DEMO_WORKSPACE_SLUG=alpha-studies
```

Set `IMAGE_TAG` to a published release tag. A clean, unforced publish moves `:latest`,
and the backend entrypoint runs `alembic upgrade head`, so the next pull of an
unpinned stack can migrate the database.

Alpha enables artifacts, reports and agent access (`docs/ops/workbench-capabilities.md`).
Artifacts, boards, templates and reports run inside the seven containers.
Create agent credentials with short lifetimes. `EMAIL_BACKEND=ses` sends mail through
SES in us-east-1 (m).

The API container reads `.env.prod`, including the session signing key and the database
owner's credentials. `backend/docker-entrypoint.sh` uses those credentials to migrate,
repair the application role and seed the metric catalog, then removes them from the
API process through `backend/drop-owner-credentials.sh`. A command run with `docker exec`
in the API container receives its configured environment, including the owner credentials.
The worker receives the restricted application `DATABASE_URL` and its runtime settings.
PostgreSQL receives its initialization settings. Keep additions to the worker
and database environments scoped to the settings each service uses.

Five values fail without naming themselves when wrong:

- **`ALLOWED_ORIGINS` must contain `https://alpha.fermplot.com`.** The setting controls
  CORS. `TrustedOriginMiddleware` (`backend/app/middleware/trusted_origin.py`) also
  uses it as the CSRF trusted set for every `POST`, `PUT`, `PATCH` and `DELETE`.
  This includes `/api/auth/login`, `logout` and `refresh` and every state-changing
  request from the experiment adapter ([empty-database-bootstrap.md](empty-database-bootstrap.md)).
  The adapter sends `Origin: <base-url>`. With a wrong origin, sign-in fails with
  `403 untrusted_origin` while everything else looks healthy.
- **`JWT_SECRET` must be at least 32 characters** (`MIN_SECRET_LENGTH` in
  `backend/app/core/tokens.py`). It signs sessions: changing it signs everyone out.
- **`POSTGRES_PASSWORD` and `MIGRATION_DATABASE_URL` must carry the same password.**
  `POSTGRES_PASSWORD` is what initdb gives the owner role `fermplot` on first start;
  `MIGRATION_DATABASE_URL` is how the backend connects as that role to migrate. If they
  differ, the entrypoint fails at `alembic upgrade`.
- **Both DSNs are required. In production, only the entrypoint creates the role that
  `DATABASE_URL` names.** Postgres's initdb hook creates `fermplot_app` with
  `docker/db/init-app-role.sql`. Only `docker-compose.dev.yml` mounts that file.
  On the production host, the entrypoint creates the role with `python -m app.db.app_role`
  (`backend/docker-entrypoint.sh`). The `docker-compose.prod.yml` file enables this
  command by setting `REPAIR_APP_DB_ROLE` to `1` by default.

  The command runs after migrations and is idempotent. It takes the role's password
  directly from `DATABASE_URL`. It then restores the minimum runtime privileges
  (`backend/app/db/app_role.py`). If either DSN is missing, the entrypoint silently
  skips the repair. On the first `up -d`, `app.db.workspace_readiness` then fails
  password authentication because the entrypoint never creates the role. Do not reuse
  the owner's password.
- Percent-encode any `/`, `+`, `@`, `:` or `#` in a password before pasting it into a
  DSN, or generate DSN-safe passwords with `openssl rand -hex 32`.

### 4. Pull and start

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/deploy.sh'
```

`deploy.sh` pulls, checks the data generation, migrates the empty database and starts
the stack. Every manual `docker compose` command requires `--env-file .env.prod`.
Compose uses `env_file:` to populate containers. It never reads that setting for
`${...}` interpolation. Without the flag, `IMAGE_TAG`, `DATABASE_URL` and the
`POSTGRES_*` values come from `.env` or are empty.

Do not *export* `IMAGE_TAG` in that shell. An exported value outranks `--env-file`
and silently defeats a pinned rollback.

Alias for the box:

```bash
echo "alias fp='docker compose --env-file /srv/fermplot/deploy/.env.prod -f /srv/fermplot/deploy/docker-compose.base.yml -f /srv/fermplot/deploy/docker-compose.prod.yml'" >> ~/.bashrc
```

### 5. Health checks

```bash
# On the box. Seven containers, all Up; backend and frontend also "(healthy)".
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml ps

# Frontend through the compose nginx.
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/            # 200

# Backend through the compose nginx. 401 is the pass: nginx reached the backend and
# the backend is enforcing. 502 means the backend is down.
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/api/auth/me  # 401

# The backend's /health checks the database and is NOT reachable through nginx: it is
# mounted at the app root, nginx routes only /api/ to the backend, and there is no
# /api/health. Ask the container.
docker exec fermplot-backend python -c \
  "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=5).read())"
# b'{"status":"healthy","database":"connected"}'

docker inspect --format '{{.Name}} {{.State.Health.Status}}' fermplot-backend fermplot-frontend
```

After (f), from anywhere:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://alpha.fermplot.com/           # 200
curl -sS -o /dev/null -w '%{http_code}\n' https://alpha.fermplot.com/api/auth/me # 401
curl -sSI https://alpha.fermplot.com/ | grep -i '^cf-\|^server'                 # served by Cloudflare
```

Once an account exists, [check the client address](logs.md#check-the-client-address).

---

## (e) First administrator, then the demo corpus

Sophie runs the command herself and types the password. The command sends no email.
The command requires `-t` because it prompts for input.

```bash
ssh -t fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec backend python -m app.db.bootstrap_admin'
```

The command prompts for the address and then prompts for the password twice. It creates
the account, the `default` workspace, the platform `admin` grant, and an admin membership.
The optional flags are `--email` (the command also reads `BOOTSTRAP_ADMIN_EMAIL`),
`--display-name`, `--workspace-slug`, `--workspace-name`, and `--force-add`.
`BOOTSTRAP_ADMIN_PASSWORD` replaces the prompt for a non-TTY run. Prefer the prompt.

Use only the project-owned administrator address (`sophie@fermplot.com`). Access-request
notifications go to the address that must be able to sign in to the review page.
Alpha's workspace is `alpha-studies`. Pass
`--workspace-slug alpha-studies --workspace-name "Demo Lab"`, then continue with
[empty-database-bootstrap.md](empty-database-bootstrap.md).

The command is idempotent and never rewrites an existing account's password. If the
database already holds accounts, the command refuses an address that does not already
belong to a platform administrator. The refusal prevents an address match from silently
promoting an ordinary user. `--force-add` overrides the refusal.

Once the stack is up, `/forgot-password` provides self-service reset. An admin can set
a password through `PATCH /api/users/{id}`. That endpoint refuses to deactivate the
last active platform administrator with a password (`409 last_platform_admin`).
Passwordless seeded administrators and workspace-only admins do not count as recovery
accounts. Create another platform administrator with a password before deactivating
the current one. The account update API offers no platform-role changes.

If no administrator can sign in, run the bootstrap command with a new administrator
address and `--force-add` to recover access. The command never resets an existing password.

**Demo corpus.** Production seeds no development data. `docker-entrypoint.sh` runs the
development personas and `DEV_DATA_PROFILE` only when `ENV=development`. It refuses
`DEV_DATA_PROFILE` otherwise. A demo host therefore needs a workspace with curated data.
Create that workspace after bootstrap from the synthetic QA corpus in
`backend/sample-data/v2/`.

The seeder is `python -m app.db.seed_demo_corpus`. **Its docstring gives the exact invocation**,
including which workspace it creates and which files it uploads. The corpus is entirely
synthetic.

That is the `--profile qa` default: ten runs, a few MB. The 1,000-run company-history
corpus is in [company-history-corpus.md](company-history-corpus.md) and needs the
[metric catalog](metric-catalog.md) first.

**Demo entry.** `/demo` signs a visitor in, without credentials, as the account
`DEMO_USER_EMAIL` names (`demo@fermplot.com` on alpha), and the login page offers
"Try the demo" while that works. `POST /api/users` cannot create it, because that
endpoint always sets a password, so create it from the container once the demo
workspace exists:

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec backend python -m app.db.ensure_demo_user'
```

The command reads the address from `DEMO_USER_EMAIL` (or `--email`). It creates the
account without a password and makes it a `viewer` of the example workspace that
`DEMO_WORKSPACE_SLUG` names (`alpha-studies` on alpha). The `--workspace-slug` flag
overrides that choice. The command is idempotent. It refuses the address without
writing anything if the account has a password, a platform role, or another membership.

The users API refuses to invite the account, set its password or grant it a membership
(`409 demo_account`). The backend applies the same check on every demo request. If
the account later holds more than `viewer` on one workspace, `/api/auth/demo` answers
`503`. The login page hides the button in that case. To check that demo sign-in works,
verify that `GET https://alpha.fermplot.com/api/auth/demo` returns `{"available":true}`.

The backend cannot renew demo sessions after `DEMO_SESSION_HOURS` (default 4). Each
visitor address (each /64 for IPv6) has its own rate budget. `/forgot-password` never
mails the demo address. The worker deletes revoked, expired and over-cap session rows every
`SESSION_PURGE_INTERVAL_SECONDS` (3600 seconds by default). If the interval changes,
update the [privacy notice](https://fermplot.com/privacy).

The [audit writer](../../backend/app/services/audit.py) stores the request IP address
and browser name only on workspace audit rows.

To close the demo, deactivate the account first, which also revokes every open demo
session:

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec backend python -m app.db.ensure_demo_user --deactivate'
```

(`PATCH /api/users/{id}` `{"is_active": false}` does the same.) Only then unset
`DEMO_USER_EMAIL` and recreate the backend. Unsetting it first leaves open demo sessions
without the session cap or the per-address budget, renewable for the full refresh
lifetime.

---

## (f) TLS, vhost, DNS

Use the [hybrid TLS rollout](hybrid-transport.md) to move the edge-to-origin path to
Cloudflare Tunnel after verifying a canary.

Order: certificate on the box, then vhost, then DNS, then flip the zone to Full
(strict). DNS first serves a Cloudflare 5xx while the origin has no cert.

### Origin CA certificate

Cloudflare Origin CA issues a 15-year certificate that only Cloudflare trusts, which is
all a Full (strict) origin needs; nothing to renew. Not certbot.

Generate the key and CSR on the box so the private key never travels:

```bash
ssh fermplot-alpha
sudo mkdir -p /etc/ssl/cloudflare && sudo chmod 700 /etc/ssl/cloudflare
sudo openssl req -new -newkey rsa:2048 -nodes \
  -keyout /etc/ssl/cloudflare/fermplot.key \
  -out /tmp/fermplot.csr \
  -subj "/CN=alpha.fermplot.com"
sudo chmod 600 /etc/ssl/cloudflare/fermplot.key
cat /tmp/fermplot.csr
```

**API route.** The Origin CA endpoint authenticates with the account's *Origin CA Key*.
Find it under Cloudflare dashboard > SSL/TLS > Origin Server > "Origin CA Key".
Pass the key as `X-Auth-User-Service-Key`. The key is separate from session and
delegated credentials.

```bash
# on the box; needs jq
CSR="$(sudo cat /tmp/fermplot.csr)"
jq -n --arg csr "$CSR" '{
  hostnames: ["alpha.fermplot.com"],
  requested_validity: 5475,
  request_type: "origin-rsa",
  csr: $csr
}' > /tmp/origin-ca.json

curl -sS -X POST https://api.cloudflare.com/client/v4/certificates \
  -H "X-Auth-User-Service-Key: $CF_ORIGIN_CA_KEY" \
  -H 'Content-Type: application/json' \
  --data @/tmp/origin-ca.json > /tmp/origin-ca-response.json

jq -r '.result.certificate' /tmp/origin-ca-response.json | sudo tee /etc/ssl/cloudflare/fermplot.pem >/dev/null
sudo chmod 644 /etc/ssl/cloudflare/fermplot.pem
rm -f /tmp/fermplot.csr /tmp/origin-ca.json /tmp/origin-ca-response.json
```

`requested_validity: 5475` is 15 years. Check `.success` in the response before trusting
the certificate; on failure `.errors` says why.

**Dashboard route.** This route produces the same result with no key needed. Go to
fermplot.com > SSL/TLS > Origin Server > Create Certificate > "Use my private key and CSR".
Paste the CSR above and select RSA, hostname `alpha.fermplot.com`, and 15 years.
Copy the PEM into `/etc/ssl/cloudflare/fermplot.pem`.

If Cloudflare generates the key for you, it shows the private key in your browser and
requires you to paste it onto the host. Prefer the CSR.

Verify:

```bash
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -subject -dates
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -modulus | md5sum
sudo openssl rsa  -in /etc/ssl/cloudflare/fermplot.key -noout -modulus | md5sum   # must match
```

### Host vhost

`docker/nginx/app-vhost.example.conf` is the server block. Its header comment explains
how to install it. The server block terminates TLS with the key and certificate above.
It restores the visitor address from `CF-Connecting-IP` for Cloudflare's published
ranges. It allows a 51M body (the app’s 50 MiB file cap plus multipart framing) and a
300s read timeout. It does not cache `/api/`.

When host nginx cannot reach `127.0.0.1:8080` (its own 502 or 504), it answers 503 with
`docker/nginx/maintenance.html`, `Retry-After: 120` and `Cache-Control: no-store`, on every
path including `/api/`. Responses from the app, its own 503s included, pass through
unchanged. Cloudflare passes the origin's 503 body through to the visitor.

```bash
scp docker/nginx/app-vhost.example.conf docker/nginx/maintenance.html fermplot-alpha:/tmp/
ssh fermplot-alpha '
  sudo install -D -m 644 /tmp/maintenance.html /var/www/fermplot/maintenance.html &&
  sudo install -m 644 /tmp/app-vhost.example.conf /etc/nginx/sites-available/alpha.fermplot.com &&
  sudo ln -sfn /etc/nginx/sites-available/alpha.fermplot.com /etc/nginx/sites-enabled/alpha.fermplot.com &&
  sudo nginx -t && sudo systemctl reload nginx'
```

`nginx -t` before every reload: a reload with a broken config leaves the old workers up.
The reload is graceful: open connections finish on the old workers, so it costs no downtime.
Without the page file the 503 still goes out, with nginx's default 503 body.

The Compose nginx serves the same page when it cannot reach the backend or frontend
and generates its own 502. An in-place deploy that restarts the backend thus shows the
page too. Compose nginx does not map 504 because the backend sends its own 504s.

`scripts/ops/maintenance-page-rehearsal.sh` runs the vhost and the compose nginx template in
Docker against dead and stub upstreams; rerun it after changing either.

### DNS and zone mode

Cloudflare zone `fermplot.com`: A record `alpha` -> `<alpha-origin-ip>`, **Proxied**. Then
SSL/TLS > Overview > **Full (strict)**. Full (strict) is what makes the origin certificate
matter; "Flexible" sends plaintext to the box and "Full" accepts any certificate.

```bash
dig +short alpha.fermplot.com          # Cloudflare anycast addresses, not <alpha-origin-ip>
curl -sSI https://alpha.fermplot.com/   # 200, server: cloudflare
```

If `dig` returns the Elastic IP, the record bypasses the Cloudflare proxy. Fix the record
first. Browsers do not trust the origin certificate by default. A browser that reaches the host
directly reports a certificate error.

---

## (g) Routine deploy

Use the [host maintenance procedure](host-maintenance.md) for system updates or a reboot.

A release is one of four kinds. `deploy.sh --classify <tag>` on the box prints the kind
and stops nothing.

| Kind | What it is | How it deploys | Who decides |
| --- | --- | --- | --- |
| `code-only` | The image's Alembic head is the revision the database is at. | `alpha-deploy.sh <tag>` | An agent can deploy it without asking. |
| `migration` | The image's head is a different revision. | `alpha-deploy.sh --allow-migration <tag>` | Sophie gives her go for each one. |
| `behind` | The image does not know the revision the database is at: a later release migrated the database. | It does not deploy. Undo the migration first ([alpha-release.md](alpha-release.md)). | |
| `rebuild` | The image reads a data generation other than the one in `/srv/fermplot/data-generation`. An image or a data root without one counts as 1. | A slot rebuild ([empty-database-bootstrap.md](empty-database-bootstrap.md)) | Sophie gives her go for each one. |

`alpha-deploy.sh` passes the approved kind to `deploy.sh`. It passes `migration` only
when it classifies the release as `migration` and the operator gave `--allow-migration`.
`deploy.sh` checks the current database under the deploy lock and refuses an unapproved
migration before stopping containers. Direct `deploy.sh` calls and slot commands omit
the approved kind and can migrate under the lock.

After a merge to `main`, publish the images, then deploy the `sha-<short>` tag in the
publish run's summary once the run succeeds. Both commands run on the Mac:

```bash
make publish-images
git fetch origin main
scripts/ops/alpha-deploy.sh sha-<short>
```

What `alpha-deploy.sh` does, what it does after a failure, the migration release and
the undo are in [alpha-release.md](alpha-release.md).

### Planner cost

`docker-compose.base.yml` starts PostgreSQL with `-c random_page_cost=1.1`: the default
of 4 assumes spinning disks and prices the `measurements` indexes above a full scan
(#594). Verify on any deploy that recreates the database container:

```bash
docker exec fermplot-db psql -U fermplot -d fermplot -Atc \
  "select setting, source from pg_settings where name = 'random_page_cost'"
# 1.1|command line
```

A running container picks up a `command:` change only when Compose recreates it.
`up -d` recreates the container when the service definition changes. That restarts the
database, and the backend returns 503 from `/health` for a few seconds. The data remains
intact because the data directory is the EBS bind mount. To undo the setting, remove the
`command:` line and run `up -d db` again.

Do not set it with `ALTER SYSTEM`: the command-line option outranks
`postgresql.auto.conf`. The hidden setting takes effect only after you remove the
`command:` line. To clear the hidden setting, run these commands.

```bash
docker exec fermplot-db psql -U fermplot -d fermplot -c "ALTER SYSTEM RESET random_page_cost"
docker exec fermplot-db psql -U fermplot -d fermplot -c "SELECT pg_reload_conf()"
```

`ALTER SYSTEM` must be its own `psql -c`: a multi-statement `-c` runs in one transaction
and `ALTER SYSTEM` refuses to run inside one.

### Schema changes

A release that carries a new Alembic revision is a `migration` release. Its steps, the
copy of the database that `deploy.sh` takes before it migrates and the undo are in
[alpha-release.md](alpha-release.md).

---

## (h) Rollback

After a slot swap, `./scripts/ops/alpha-slot.sh rollback` puts the previous data and tag
back. If deploy or health fails, run `rollback` again after fixing the error to resume
the same slot. [Slot rollback procedure](empty-database-bootstrap.md#10-swap)

After a code-only deploy, deploy the previous tag from the Mac.

```bash
tail -n 5 ~/.config/fermplot/alpha-deploys.log   # the tags and digests that ran before
scripts/ops/alpha-deploy.sh sha-<short>
```

`sha-<short>` identifies the commit the build used for the images.
`docker buildx imagetools inspect ghcr.io/sophieships/fermplot/backend:sha-<short>`
confirms a tag exists in the public backend package. A tag never moves (c), so its
digest is the `from_images=` of the log line. An automatic rollback by `alpha-deploy.sh`
and a slot rollback start the recorded digests without pulling. See
[releases on alpha](alpha-release.md#after-a-failure) for rollbacks to private images.

**Rolling code back does not roll the schema back.** The baseline refuses downgrades.
An image from before a migration does not know the revision the database is at.
`alpha-deploy.sh` classifies that tag as `behind` and refuses it. Undo the migration
first ([alpha-release.md](alpha-release.md)), or restore the database from (i).

---

## (i) Backups and restore

**Backups run on the box.** `scripts/ops/pg-backup-to-s3.sh` pipes
`pg_dump | gzip | aws s3 cp -` to `s3://fermplot-backups-<aws-account-id>/alpha/<UTC date>.sql.gz`,
logging to `/var/log/fermplot-backup.log`. It builds the bucket name from the account
its credentials belong to; `FERMPLOT_BACKUP_BUCKET` overrides it, and
`scripts/ops/pg-restore-rehearsal.sh` does the same. It needs no AWS keys: the instance profile
`fermplot-alpha-backup` carries `s3:PutObject` and `s3:ListBucket` on that bucket and no
`s3:GetObject`.

The bucket's lifecycle rule deletes each dump 35 days after upload
([SQL backup retention](data-volume-recovery.md#sql-backup-retention)).

Install the backup job after you sync the script to the host in (d)(2). Use the
[backup client rollout](hybrid-transport.md#backup-uploads) to verify hybrid TLS on S3
before switching the root cron entry:

```bash
ssh fermplot-alpha
sudo touch /var/log/fermplot-backup.log && sudo chmod 640 /var/log/fermplot-backup.log
sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh --suffix install-check
sudo tail -20 /var/log/fermplot-backup.log
```

Root's crontab (`sudo crontab -e`) carries:

```cron
41 9 * * * FERMPLOT_DEPLOY_DIR=/srv/fermplot/deploy FERMPLOT_BACKUP_PREFIX=alpha /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh
```

09:41 UTC is off the hour and in the small hours of US Pacific. Root, because the log
file and the docker socket both need it. Cron sends no mail: the script writes only to
its log and the box has no mail agent. The script appends the system directories to
`PATH`; cron's does not include `docker` or `aws`.

**Backup heartbeat.** After `aws s3 ls` finds the uploaded object, the script publishes
`backup_succeeded` = 1 (namespace `fermplot/capacity`, dimension `Prefix=alpha`, us-east-1).
If the dump, upload, or check fails, the script publishes nothing and exits 1.

If something kills a backup during the dump, it can still upload that day's object.
gzip closes a valid stream over a truncated dump. The dump passes `gzip -t` and can restore without
an error. Before using the object, check the backup log for a successful backup that
wrote the key. If the backup failed, rerun the script with a fresh `--suffix`.

The existing `fermplot-cloudwatch-capacity-metric` policy allows the heartbeat.
The `fermplot-backup-missed` alarm fires after 26 hourly periods without a heartbeat.
The alarm calls the email function. The operator creates the alarm with the CLI, alongside
the stuck-state alarms ([stuck-states.md](stuck-states.md#schedule-and-alarms)).
Setting `backup_alert_email` imports the alarm into the
[backup Terraform configuration](data-volume-recovery.md). Check the alarm state after
a successful backup.

```bash
aws cloudwatch describe-alarms --region us-east-1 --alarm-names fermplot-backup-missed \
  --query 'MetricAlarms[].{state:StateValue,missing:TreatMissingData}'
```

To test delivery, temporarily set the alarm state with `aws cloudwatch set-alarm-state
--region us-east-1 --alarm-name fermplot-backup-missed --state-value ALARM
--state-reason rehearsal`. The next metric evaluation restores its computed state.

Confirm the schedule and list the seven most recently modified backups:

```bash
sudo crontab -l | grep pg-backup
TZ=UTC aws s3 ls s3://fermplot-backups-<aws-account-id>/alpha/ --human-readable \
  | awk '$NF ~ /\.sql\.gz$/' | LC_ALL=C sort -k1,1 -k2,2 | tail -n 7
```

**Run the restore rehearsal on the Mac only.** The instance profile is write-only on
purpose. On the host, `aws s3 cp` *down* returns `AccessDenied`. Granting `s3:GetObject`
would let a compromised host read its own backup history. The Mac's `aws` authenticates
as `arn:aws:iam::<aws-account-id>:user/<iam-user>`.

```bash
cd <your fermplot checkout>
./scripts/ops/pg-restore-rehearsal.sh
```

The script downloads the `alpha/*.sql.gz` object with the most recent modification time.
It checks the gzip stream and starts a disposable `postgres:16-alpine` container.
It creates the `fermplot` and `fermplot_app` roles that the dump's `OWNER`/`GRANT`
statements name. A plain `pg_dump` carries no `CREATE ROLE`.

The script restores the dump with `ON_ERROR_STOP=1` and prints row counts for `users`,
`workspaces` and `runs`. It removes the container on exit, whether the rehearsal succeeds
or fails. A nonzero exit means the backup is unusable.

When something kills the rehearsal, the script skips cleanup. Examples include SIGKILL
and a closed laptop lid that ends the shell.
The next rehearsal replaces the `fermplot-restore-rehearsal` container. The `mktemp -d`
directory still holds the downloaded production dump. The script prints no path for it.
Find it with `ls -d "${TMPDIR:-/tmp}"/tmp.*/backup.sql.gz` and delete the directory by
its literal path.

Rehearse at least quarterly, and before any migration that is not trivially reversible.

**Restoring for real** is destructive:

```bash
# on the box, with the stack stopped except the database
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  stop backend worker frontend nginx
# copy the chosen dump up from the Mac (the box cannot fetch it):
#   scp <dump>.sql.gz fermplot-alpha:/tmp/
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1 \
  -c 'ALTER DATABASE fermplot RENAME TO fermplot_failed'
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1 \
  -c 'CREATE DATABASE fermplot OWNER fermplot'
gzip -dc /tmp/<dump>.sql.gz | docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d fermplot -v ON_ERROR_STOP=1
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

The dump is a plain `pg_dump` with no `CREATE DATABASE`. You must pipe it into an
empty `fermplot` database. With `-d postgres`, the load would put every table into the
`postgres` database. Keeping the old database as `fermplot_failed` needs its size in
free space on the data volume (`df -h /srv/fermplot`). Drop it with
`DROP DATABASE fermplot_failed` once the restored stack passes the health checks in
(d)(5). Rehearse the exact commands in the disposable container first.

If the `gzip -dc | psql` load stops partway through, `fermplot` holds only part of the
dump and the app services remain stopped. Do not rerun the block from the top. The
rename would fail because `fermplot_failed` already exists. It holds the only good copy.
Run `DROP DATABASE fermplot`, then only the `CREATE DATABASE` and `gzip -dc` steps,
then `up -d`.

[Data-volume snapshots and recovery](data-volume-recovery.md) covers scheduled snapshots,
backup alarms, and recovery of uploads and retained inputs.

---

## (j) Audit partitions

PostgreSQL partitions `audit_logs` by `event_time`. The frozen baseline attaches the
monthly partitions (2026-05 through 2026-08) and `audit_logs_default`. Nothing creates
later monthly partitions. PostgreSQL therefore stores every row from 2026-09 onward in
the default partition. Reads still use the parent table. There is no monthly task to run.

See `docs/ops/audit-partitions.md` for the partition layout and what it takes to change it.

---

## (k) Cost and footprint checklist

Run after every deploy that changed compose, and whenever cost looks wrong:

```bash
ssh fermplot-alpha 'docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"'
```

**Five containers:**

| Container | Image |
| --- | --- |
| `fermplot-backend` | `ghcr.io/sophieships/fermplot/backend` |
| `fermplot-worker` | `ghcr.io/sophieships/fermplot/backend` |
| `fermplot-frontend` | `ghcr.io/sophieships/fermplot/frontend` |
| `fermplot-nginx` | `nginx:alpine` |
| `fermplot-db` | `postgres:16-alpine` |

Other unexpected containers (a second stack from an `up` in the wrong directory, a `postgres` started for inspection) are a bug or a cost.

- **Host nginx runs, from systemd.** `sudo ss -tlnp | grep -v 127.0.0.1` shows only
  `:22`, `:80`, `:443`. Port 8080 is bound to `127.0.0.1` only.
- **Instance type is `t4g.medium`.**
- **Check the Elastic IP's attachment.** AWS bills an unattached Elastic IP by the hour.
  A stop/start without an EIP leaves one behind. On the Mac, `aws ec2 describe-addresses`
  must show an `InstanceId` for `<alpha-origin-ip>` (`--region us-west-1`).
- **Only the publish workflow builds images.** `gh run list --workflow publish-images.yml`
  shows one run per release. The repository is public, so its runs on standard
  GitHub-hosted runners count against no minute cap.
- **Two EBS volumes**, 20 GB root and 40 GB data, and one S3 bucket under a 35-day
  lifecycle. Watch `df -h /srv/fermplot` and
  `aws s3 ls s3://fermplot-backups-<aws-account-id>/alpha/ --summarize --human-readable`. The
  [company-history corpus](company-history-corpus.md) uses about 11 MB of database per run.
  The full 1,000 runs therefore use 10-11 GB of the data volume. The nightly dump of
  that data goes to S3 too. The retained-storage floor and allowance also use that
  volume ([empty-database-bootstrap.md](empty-database-bootstrap.md)).
- **One CloudWatch log group**, `fermplot-alpha` in `us-east-1`, with 30 days of
  retention ([logs.md](logs.md)). Alpha wrote about 60 MB of log a month in December 2026,
  and the free tier covers 5 GB. Watch
  `aws logs describe-log-groups --region us-east-1 --log-group-name-prefix fermplot-alpha --query 'logGroups[].storedBytes'`.
- **Image space.** Before pulling, `deploy.sh` checks free space on Docker's data
  volume against an estimate from local release images. After the stack is healthy,
  it removes unused fermPlot image tags and keeps the two newest releases and images
  referenced by containers or rollback slots. Never run `docker system prune --volumes`.

---

## (l) `app.fermplot.com` cutover

Not scheduled; only after Sophie approves go-live.

**No data migrates.** The legacy Dash app had its own store and carried no users.

1. Point `app.fermplot.com` at this stack with a proxied record or a Cloudflare redirect.
2. Decide what to do with the old personal-domain `app.` hostname at the same time.
3. Retire the legacy operations files afterward.

For a proxied record, use `<alpha-origin-ip>` with its own server block carrying the
same `proxy_pass http://127.0.0.1:8080`. This option needs an origin certificate that
covers the hostname (f). For a Cloudflare redirect, use `https://alpha.fermplot.com`.

The old personal-domain hostname should not outlive the rename. The legacy operations
files are `fermPlot_server/` and the production regions of
`fermPlot-infrastructure/ansible/playbook.yml`, which target only `test.*` hosts. No one
rewrote those for this host. A separate follow-up tracks their retirement
after the cutover.

---

## (m) Access requests and invites

The public sign-up form (`/request-access`, `POST /api/auth/request-access`) writes an
`access_requests` row and emails `ACCESS_REQUEST_NOTIFY_TO` (`sophie@fermplot.com`).
Sign in to approve requests on `/admin/access-requests`
(`POST /api/access-requests/{id}/approve`). Never approve from a link in the email.
If the link approves on GET, prefetching or forwarding the email risks accidental
approval.

On approval, FermPlot creates the account and a workspace for that account to administer.
FermPlot optionally grants viewer access to the shared example workspace and optionally
grants platform admin. It then emails the requester a single-use invite link
(`/invite/accept?token=...`). The link sets the requester's password and signs them in.
Two settings affect what approval grants.

- `DEMO_WORKSPACE_SLUG` (default `demo-lab`) names the example workspace. Approval admits
  the new account to that workspace as a `viewer`. The account can read the shared runs
  and change nothing. If no workspace has that slug, the option grants nothing.
- `RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` (unset by default) gives the new workspace
  that retained-storage allowance with an audit row, once the capacity row exists
  (`docs/ops/retained-storage.md`). Unset, the workspace's response jobs fail
  `storage_refused` until an operator applies a plan for it.

**Alpha sends mail through SES.** Alpha has used `EMAIL_BACKEND=ses` in us-east-1 since
2026-10-09. Alpha uses SES to send the notification and every invite and reset message.
Sending is best effort. If a message does not arrive, forward `invite_url` from the approve
response or the review page. With JSON logging, `EMAIL_BACKEND=console` sends nothing
and logs only a notice because invite links carry tokens.

### Sending through SES

See [SES recipient TLS](ses-delivery.md) for the delivery policy and rollout.

`EMAIL_BACKEND=ses` sends through Amazon SES with the instance profile's credentials.
The host has no AWS keys. The instance role's policy grants `ses:SendEmail` on both the
`fermplot.com` identity and the configuration set below (Terraform, PR #866).
The sender (`EMAIL_FROM`) must be on that verified domain.

**SES reports bounces and complaints.** Every send goes through the SES configuration
set `fermplot-beta`. The `fermplot.com` identity uses it by default.
`EMAIL_SES_CONFIGURATION_SET=fermplot-beta` in `.env.prod` keeps the configuration set
in use if the identity changes. Its event destination publishes `BOUNCE`, `COMPLAINT`,
`REJECT`, `RENDERING_FAILURE` and `DELIVERY_DELAY` events to the SNS topic
`arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events`.

The topic sends email to `sophie@fermplot.com`. The subscription starts delivering only
after the recipient confirms the "AWS Notification -
Subscription Confirmation" email. The administrator receives notice of a hard bounce
on an invite even though the API answered 202. AWS also reviews bounce handling first when
deciding production access. Verify these settings from the Mac.

```bash
aws sesv2 get-configuration-set-event-destinations --configuration-set-name fermplot-beta \
  --query 'EventDestinations[].{name:Name,enabled:Enabled,types:MatchingEventTypes}'
aws sns list-subscriptions-by-topic --topic-arn arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events \
  --query 'Subscriptions[].{endpoint:Endpoint,arn:SubscriptionArn}'   # "PendingConfirmation" until confirmed
aws iam get-role-policy --role-name fermplot-alpha-backup --policy-name <ses policy> \
  --query PolicyDocument.Statement[0].Resource        # both ARNs: the identity and the configuration set
```

The role policy must list the configuration set's ARN. SES authorizes `SendEmail`
against every resource the call names. If the role may not use the configuration set
for a send, SES refuses the send with `AccessDeniedException`. The mail module logs
and suppresses this error like any other delivery failure. Every send goes through the
set. You can test the bounce topic by using `bounce@simulator.amazonses.com` as an
approved request's address.

**SES has production access in us-east-1** (case 178746847800447, review status
`GRANTED`, 50,000 messages a day). Invites and resets therefore reach any address.
SES uses DKIM to verify `fermplot.com` there. The configuration set above also lives there.
`aws sesv2 get-account --region us-east-1` reports `ProductionAccessEnabled` and
`Details.ReviewDetails.Status`. us-west-1 is still in the sandbox and sends nothing:
`AWS_REGION` stays `us-east-1` even though the box runs in us-west-1.

To resend an invite or give any existing account a link to set its password, sign in
as a platform admin. Call `POST /api/users/{user_id}/invite`. The endpoint returns the
link and emails it. For self-service reset, `/forgot-password`
(`POST /api/auth/forgot-password`, always 202) emails a one-hour, single-use link to
`/reset-password?token=...`. The link sets the password and signs the requester in.

FermPlot ties each link to the password hash at the time it issues the link. Issuing a
new link does not invalidate an older unused one. Setting the password invalidates it.

A backup restore (i) discards every account that someone created after the backup.
This discards the user IDs named by outstanding invite and password-reset tokens for
those accounts. Those links stop working. After the restore, ask any tester who lost
their account to request access again. Approve the new request. For an account that still
exists, use `/forgot-password` to recover from an expired, used, or replaced invite.

Schema changes do not touch accounts. During a routine deploy (g), `alembic upgrade head`
applies the revision to the existing data. This procedure never rebuilds the database.

The deployment operator handles privacy requests through the
[personal data runbook](personal-data-requests.md). The
[privacy notice](https://fermplot.com/privacy) also promises an email to account holders
about large changes.
