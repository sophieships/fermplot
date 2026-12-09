# Production Deployment — `alpha.fermplot.com`

The deployment authority for FermPlot's one deployment, `alpha.fermplot.com`.
`docker/README.md` covers local Docker only. Host and AWS facts below were verified on
2026-09-23. Where a command needs a value that changes, the value is named; otherwise
the command is copy-pasteable. `<aws-account-id>` is the AWS account number:
`aws sts get-caller-identity --query Account --output text` prints it. `<alpha-origin-ip>`
is the Elastic IP: after the `terraform init` in (b), `terraform output -raw public_ip` in
`infra/alpha/` prints it. The service topology follows the current Compose files;
recheck host observations before a maintenance window.

Section letters (a)-(m) are referenced from other docs; keep them. The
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

Images are built on the Mac and pushed to GHCR; the box only pulls. GitHub Actions
never builds an image.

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

`nofail` is required: without it a detached data volume stops the box booting into
anything reachable over SSH. A drop-in from `infra/alpha/bootstrap-host.sh` sets
`RequiresMountsFor=/srv/fermplot` on `docker.service`, so a boot without the volume
leaves Docker failed with `Dependency failed` and starts no container. Once the volume
is attached, `sudo systemctl start docker` mounts it and starts the stack.

Production without the CloudWatch overlay keeps up to three 10 MB `json-file` logs per
service on the root volume. `docker logs <container>` reads those files. Alpha uses the
CloudWatch overlay with the local cache disabled. Read its container logs in
[CloudWatch](logs.md#read-the-logs).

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
EOF
terraform init -backend-config="path=$HOME/.local/state/fermplot-alpha-infra/terraform.tfstate"
terraform plan -var-file=$HOME/.local/state/fermplot-alpha-infra/terraform.tfvars
```

AWS credentials and `CLOUDFLARE_API_TOKEN` come from the environment. Read the plan
before any apply: for an existing host it should list only the change you made.

### Data directory ownership

The data directories are bind-mounted into containers that run as non-root, and a
container cannot chown its own mount. Once, on the host:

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
  upload fail with `EACCES`. `storage` is the mount, not `storage/uploads`: the
  retained-file exclusion locks are created beside `uploads`
  (`docs/ops/retained-storage.md`), so the parent must be writable too.
- `70:70` is `postgres` in `postgres:16-alpine`. That image's entrypoint chowns
  `PGDATA` itself, so this line is a precaution only.
- `corpus` is bind-mounted **read-only** at `/corpus`, so the container user does not
  matter, but `ubuntu` must own it because the [corpus load](company-history-corpus.md) `rsync`s into it over `ssh`.
  Compose creates it root-owned on first `up` if missing; the stack starts either way,
  but that copy fails until it is chowned.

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

## (c) Publishing images (on the Mac)

```bash
cd <your fermplot checkout>
git checkout main && git pull
make publish-images
```

`make publish-images` exports the `HEAD` commit with `git archive` and uses the export
for both Dockerfiles and every build context. Local edits and files outside the commit
are excluded. Every publish requires a successful `ci.yml` run on `main` (push or
dispatch) or a successful merge train status for that exact commit.

By default, the checkout must be clean and on `main` at `origin/main`. `FORCE=1`
skips those checkout checks. The buildx builder `fermplot-multiarch` builds
`linux/arm64,linux/amd64` for the backend and frontend under `sha-<short>`.
Only a clean, unforced publish moves `:latest`, after both release tags are available.
The release packages are `ghcr.io/sophieships/fermplot/backend` and
`ghcr.io/sophieships/fermplot/frontend`. Builds read and write the registry cache at
`ghcr.io/sophieships/fermplot-backend:buildcache` and
`ghcr.io/sophieships/fermplot-frontend:buildcache` in the private packages.

**A published `sha-<short>` tag never moves.** Before it builds an image,
`make publish-images` asks the registry for that image's `sha-<short>` tag:

- The registry has the tag: the image is not built and not pushed. The recipe prints its
  digest (`ghcr.io/sophieships/fermplot/<image>@sha256:...`).
- The registry answers that the tag is not found: the recipe builds and pushes the image
  and prints the new digest.
- Any other answer (no network, no login, a registry error): the recipe stops before it
  builds.

To replace a bad image, merge a fix and publish the new commit. Do not delete a tag to
publish it again: a rebuild gives a new digest, and the deploy log and the slot records
name the old one.

The frontend image holds no settings, so one image serves every deployment. The browser
asks the backend for the auth mode. Production uses `jwt`, the default when
`AUTH_MODE` is unset.

One-time push credential, Sophie's login:

```bash
gh auth refresh -s write:packages,read:packages
gh auth token | docker login ghcr.io -u sophieships --password-stdin
```

Verify a publish is multi-arch:

```bash
docker manifest inspect ghcr.io/sophieships/fermplot/backend:latest | grep architecture
docker manifest inspect ghcr.io/sophieships/fermplot/frontend:latest | grep architecture
```

### Two-node builder: amd64 on the build host

`fermplot-multiarch` has two nodes: the Mac builds `linux/arm64` natively and
the build host (x86_64, over Tailscale SSH) builds `linux/amd64` natively. Under QEMU
on the Mac the amd64 Next.js build took 72 minutes (2026-08-26), long enough for the
buildx client session to expire, after which the push loops on
`no active session ... context deadline exceeded`. With both legs native a frontend
publish takes minutes.

One-time setup on the Mac (`make publish-images` creates the builder if missing; these
commands add and pin the nodes):

```bash
docker buildx create --append --name fermplot-multiarch \
  --platform linux/amd64 ssh://<user>@<build-host>
# Pin the Mac node to arm64. Without this buildx still hands amd64 to the Mac's
# emulated leg, because that node advertises linux/amd64 too.
docker buildx create --name fermplot-multiarch --node fermplot-multiarch0 \
  --platform linux/arm64 desktop-linux
docker buildx inspect --bootstrap fermplot-multiarch   # both nodes "running"
```

The box needs no GHCR login: registry credentials travel from the Mac's docker config
through the build session. The daemon must be reachable as
`docker -H ssh://<user>@<build-host> info`; check that first when the node shows
`inactive`. Prove routing with a throwaway build; the amd64 line must print the box's
CPU, not `VirtualApple`:

```bash
printf 'FROM alpine:3.20\nRUN grep -m1 "model name" /proc/cpuinfo || uname -m\n' > /tmp/Dockerfile.route
docker buildx build --builder fermplot-multiarch --platform linux/amd64,linux/arm64 \
  --no-cache --progress=plain /tmp
```

If the push stalls on `no active session`, stop the client (Ctrl-C) and run
`make publish-images` again. A tag appears in the registry only after its whole image is
pushed, so the rerun keeps each image whose tag exists and builds only the missing one.
The built layers are still in the builder's cache, so that build hits `CACHED` on both
frontend build legs and only pushes. Deploy only after a run that ends with both digests
printed.

Docker Desktop gives the Mac node as many CPUs as its VM has (Settings > Resources); a
2-CPU VM made even the native arm64 leg take about 10 minutes.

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

`--relative` preserves `docker/nginx/...` and `scripts/ops/...` under the destination;
the compose file bind-mounts the nginx files by relative path, so a flattened copy
starts an nginx container with no config.

After the first deploy, `scripts/ops/alpha-deploy.sh` (g) syncs the same files on every
deploy, from the commit of the tag it deploys.

The compose nginx reads its template only when it starts, and `up -d` does not recreate a
container whose bind-mounted file changed: after a sync that changed `docker/nginx/*`, run
`docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml restart nginx`
on the box. Recreating `backend` or `frontend` needs no nginx restart: the template
re-resolves both names through Docker's DNS every 10 s, so a container that comes back on a
new address is reached within that window. `scripts/ops/nginx-reresolve-rehearsal.sh`
checks this on a workstation's Docker.

The production stack runs one API process and one worker from the same
backend image. The worker waits for the API health check, so the entrypoint has applied
migrations and readiness checks before it claims jobs. The API and worker bind the same `/srv/fermplot/storage` parent at `/app/storage`, with
uploads under it. Default connection ceilings are 10 for the API and 3 for the worker;
the worker's job threads add eighteen unpooled connections. `make ci-compose` renders the production overlays and enforces the shared
image, storage mount, worker command,
and connection budget, including the 20-connection operator and maintenance reserve.

### 3. `.env.prod`

Created on the box, once, mode 600. Never committed; never leaves the box.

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
Mint agent credentials with short
lifetimes. `EMAIL_BACKEND=ses` sends mail through SES in us-east-1 (m).

The API container reads `.env.prod`, including the session signing key and the database
owner's credentials. `backend/docker-entrypoint.sh` uses those credentials to migrate,
repair the application role and seed the metric catalogue, then removes them from the
API process through `backend/drop-owner-credentials.sh`. A command run with `docker exec`
in the API container receives its configured environment, including the owner credentials.
The worker receives the restricted application `DATABASE_URL` and its runtime settings.
PostgreSQL receives its initialization settings. Keep additions to the worker
and database environments scoped to the settings each service uses.

Five values fail without naming themselves when wrong:

- **`ALLOWED_ORIGINS` must contain `https://alpha.fermplot.com`.** Besides CORS,
  `TrustedOriginMiddleware` (`backend/app/middleware/trusted_origin.py`) uses it as the
  CSRF trusted set for every `POST`, `PUT`, `PATCH` and `DELETE`, including
  `/api/auth/login`, `logout` and `refresh` and every state-changing request from the
  experiment adapter ([empty-database-bootstrap.md](empty-database-bootstrap.md)), which sends `Origin: <base-url>`. A wrong origin fails
  sign-in with `403 untrusted_origin` while everything else looks healthy.
- **`JWT_SECRET` must be at least 32 characters** (`MIN_SECRET_LENGTH` in
  `backend/app/core/tokens.py`). It signs sessions: changing it signs everyone out.
- **`POSTGRES_PASSWORD` and `MIGRATION_DATABASE_URL` must carry the same password.**
  `POSTGRES_PASSWORD` is what initdb gives the owner role `fermplot` on first start;
  `MIGRATION_DATABASE_URL` is how the backend connects as that role to migrate. If they
  differ, the entrypoint fails at `alembic upgrade`.
- **Both DSNs are required, and `DATABASE_URL` names a role nothing else in production
  creates.** `fermplot_app` is created by `docker/db/init-app-role.sql` from Postgres's
  initdb hook, and only `docker-compose.dev.yml` mounts that file. On this box the role
  is created by the entrypoint's `python -m app.db.app_role`
  (`backend/docker-entrypoint.sh`), which `docker-compose.prod.yml` enables by
  defaulting `REPAIR_APP_DB_ROLE` to `1`. It runs after migrations, is idempotent, and
  sets the role's password to exactly what `DATABASE_URL` carries before re-granting
  the least-privilege runtime set (`backend/app/db/app_role.py`), so the DSN is the
  source of truth for that password. The entrypoint skips the repair silently if either
  DSN is missing, and the first `up -d` then dies in `app.db.workspace_readiness` with a
  password-authentication failure for a role that was never created. Do not reuse the
  owner's password.
- Percent-encode any `/`, `+`, `@`, `:` or `#` in a password before pasting it into a
  DSN, or generate DSN-safe passwords with `openssl rand -hex 32`.

### 4. Pull and start

```bash
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/deploy.sh'
```

`deploy.sh` pulls, checks the data generation, migrates the empty database and starts
the stack. For any `docker compose` command by hand, `--env-file .env.prod` is required: `env_file:` populates containers but is never read
for `${...}` interpolation, so without the flag `IMAGE_TAG`, `DATABASE_URL` and the
`POSTGRES_*` values interpolate from `.env` or from nothing. Do not *export*
`IMAGE_TAG` in that shell: an exported value outranks `--env-file` and silently defeats
a pinned rollback.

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

Once an account exists, check that the backend sees the real client IP through both
proxy hops. Sign in to alpha from a private browser window. In the Network panel, copy
the `X-Request-ID` response header from the successful `POST /api/auth/login`. In the
same window, check your public address in the `ip=` line at
`https://alpha.fermplot.com/cdn-cgi/trace`.

From your workstation, find the session ID in the sign-in message:

```bash
aws logs tail fermplot-alpha --region us-east-1 --since 10m --log-stream-names fermplot-backend \
  --filter-pattern '{ $.request_id = "<request-id>" && $.message = "Signed in user *" }'
```

On the box, from the deploy directory, read that session's address. It must match the
public address from your browser. Sign-in records and the rate limiter use the same
client address resolver.

```bash
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T -e PGOPTIONS='-c default_transaction_read_only=on' db \
  sh -c 'exec psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v session_id="$1"' sh '<session-id>' <<'SQL'
SELECT ip_address FROM user_sessions WHERE id = :'session_id'::uuid;
SQL
```
---

## (e) First administrator, then the demo corpus

Sophie runs this herself and types the password; nothing is emailed. `-t` is required
because the command prompts.

```bash
ssh -t fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec backend python -m app.db.bootstrap_admin'
```

It prompts for the address, then the password twice, and creates the account, the
`default` workspace, the platform `admin` grant, and an admin membership. Optional
flags: `--email` (also read from `BOOTSTRAP_ADMIN_EMAIL`), `--display-name`,
`--workspace-slug`, `--workspace-name`, `--force-add`. `BOOTSTRAP_ADMIN_PASSWORD`
replaces the prompt for a non-TTY run; prefer the prompt. Use the project-owned
administrator address (`sophie@fermplot.com`), not a personal one: access-request
notifications go to the address that must be able to sign in to the review page.
Alpha's workspace is `alpha-studies`: pass
`--workspace-slug alpha-studies --workspace-name "Demo Lab"`, then continue with [empty-database-bootstrap.md](empty-database-bootstrap.md).

The command is idempotent and never rewrites an existing account's password. It refuses
if the database already holds accounts and the given address is not already a platform
administrator; `--force-add` is the override, because a colliding address would
otherwise silently promote an ordinary user.

Once the stack is up, `/forgot-password` is the self-service reset, and an admin can set
a password through `PATCH /api/users/{id}`. That endpoint refuses to deactivate the
last active platform administrator with a password (`409 last_platform_admin`);
passwordless seeded administrators and workspace-only admins do not count as recovery
accounts. Create another platform administrator with a password before deactivating
the current one. Platform-role changes are not exposed by the account update API.
For operator recovery when no administrator can sign in, run the bootstrap command
with a new administrator address and `--force-add`; it never resets an existing password.

**Demo corpus.** Production seeds no development data: `docker-entrypoint.sh` runs the
development personas and `DEV_DATA_PROFILE` only when `ENV=development`, and refuses
`DEV_DATA_PROFILE` otherwise. A demo box therefore needs a curated workspace created
after bootstrap from the synthetic QA corpus in `backend/sample-data/v2/`. The seeder is
`python -m app.db.seed_demo_corpus`; **its docstring gives the exact invocation**,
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

It reads the address from `DEMO_USER_EMAIL` (or `--email`), creates the account with
no password, and makes it a `viewer` of the example workspace `DEMO_WORKSPACE_SLUG`
names (`alpha-studies` on alpha; `--workspace-slug` overrides it). It
is idempotent, and it refuses, writing nothing, when the address belongs to an
account with a password, a platform role or another membership. The users API
refuses to invite the account, set its password or grant it a membership
(`409 demo_account`). The backend applies the same check on every demo request: if
the account later holds more than `viewer` on one workspace, `/api/auth/demo` answers
`503` and the login page hides the button. `GET https://alpha.fermplot.com/api/auth/demo` answering
`{"available":true}` is the check that the entry works.

Demo sessions cannot be renewed after `DEMO_SESSION_HOURS` (default 4), each visitor
address (each /64 for IPv6) has its own rate budget, and `/forgot-password` never mails
the demo address. The worker deletes revoked, expired and over-cap session rows every
`SESSION_PURGE_INTERVAL_SECONDS` (3600 seconds by default). If the interval changes,
update the [privacy notice](https://fermplot.com/privacy).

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

**API route.** The Origin CA endpoint authenticates with the account's *Origin CA Key*
(Cloudflare dashboard > SSL/TLS > Origin Server > "Origin CA Key"), passed as
`X-Auth-User-Service-Key`; which is separate from session and delegated credentials:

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

**Dashboard route**, equivalent, no key needed: fermplot.com > SSL/TLS > Origin Server >
Create Certificate > "Use my private key and CSR" (paste the CSR above), RSA, hostname
`alpha.fermplot.com`, 15 years; copy the PEM into
`/etc/ssl/cloudflare/fermplot.pem`. Letting Cloudflare generate the key instead shows
the private key in a browser and requires pasting it onto the box; prefer the CSR.

Verify:

```bash
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -subject -dates
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -modulus | md5sum
sudo openssl rsa  -in /etc/ssl/cloudflare/fermplot.key -noout -modulus | md5sum   # must match
```

### Host vhost

`docker/nginx/app-vhost.example.conf` is the server block; its header comment carries
the install detail. It terminates TLS with the pair above, restores the visitor address
from `CF-Connecting-IP` for Cloudflare's published ranges, allows a 51M body (the app’s
50 MiB file cap plus multipart framing) and a 300s read timeout, and does not cache `/api/`.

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

The compose nginx serves the same page when it cannot reach the backend or the frontend
(its own 502 only), so an in-place deploy that restarts the backend shows the page too. It
does not map 504: the backend sends its own 504s.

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

`dig` returning the Elastic IP means the record is grey-clouded. Fix that first: the
origin certificate is not publicly trusted, so a browser reaching the box directly gets
a certificate error.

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

After a merge to `main`, publish the images, then deploy the `sha-<short>` tag that the
publish printed. Both commands run on the Mac:

```bash
cd <your fermplot checkout> && git checkout main && git pull && make publish-images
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

A `command:` change reaches a running container only when the container is recreated;
`up -d` does that when the service definition changed. It restarts the database: a few
seconds of `/health` 503 from the backend, no data loss (the data directory is the EBS
bind mount). To back the setting out, remove the `command:` line and `up -d db` again.

Do not set it with `ALTER SYSTEM`: the command-line option outranks
`postgresql.auto.conf`, so the hidden value would surface only after the `command:` line
is removed. To clear one:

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

`sha-<short>` identifies the commit the images were built from.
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

Install (the script is synced to the box by (d)(2)). Use the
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

**Backup heartbeat.** After `aws s3 ls` finds the uploaded
object, the script publishes `backup_succeeded` = 1 (namespace `fermplot/capacity`,
dimension `Prefix=alpha`, us-east-1); a failed dump, upload or check publishes nothing
and the script exits 1. A run killed mid-dump can still upload that day's object: gzip
closes a valid stream over a truncated dump, which passes `gzip -t` and can restore without
an error. Check the backup log for a successful run that wrote the key before using the
object. If the run failed, rerun the script with a fresh `--suffix`. The existing
`fermplot-cloudwatch-capacity-metric` policy allows the heartbeat. The
`fermplot-backup-missed` alarm fires after 26 hourly periods without it and calls the
alarm email function; it is created with the CLI, beside the stuck-state alarms
([stuck-states.md](stuck-states.md#schedule-and-alarms)). Setting `backup_alert_email`
imports it into the [backup Terraform configuration](data-volume-recovery.md). Check the
state after a successful backup:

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

**Restore rehearsal runs on the Mac**, not on the box. The instance profile is write-only
on purpose: `aws s3 cp` *down* returns `AccessDenied` there, and granting `s3:GetObject`
would let a compromised box read its own backup history. The Mac's `aws` is
authenticated as `arn:aws:iam::<aws-account-id>:user/<iam-user>`.

```bash
cd <your fermplot checkout>
./scripts/ops/pg-restore-rehearsal.sh
```

It downloads the `alpha/*.sql.gz` object with the most recent modification time,
checks the gzip stream, starts a throwaway `postgres:16-alpine`, creates the
`fermplot` and `fermplot_app` roles the dump's
`OWNER`/`GRANT` statements name (a plain `pg_dump` carries no `CREATE ROLE`), restores
with `ON_ERROR_STOP=1`, prints row counts for `users`, `workspaces` and `runs`, and
removes the container on exit, success or failure. Non-zero exit means the backup is not
usable. A killed rehearsal (SIGKILL, a closed laptop lid that ends the shell) skips that
cleanup: the next run replaces the `fermplot-restore-rehearsal` container, but the
`mktemp -d` directory holding the downloaded production dump stays. The script prints no
path for it; find it with `ls -d "${TMPDIR:-/tmp}"/tmp.*/backup.sql.gz` and delete that
directory by its literal path.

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

The dump is a plain `pg_dump` with no `CREATE DATABASE`, so it must be piped into an
empty `fermplot` database: piped into `-d postgres` it would load every table into the
`postgres` database. Keeping the old database as `fermplot_failed` needs its size free on
the data volume (`df -h /srv/fermplot`); drop it with `DROP DATABASE fermplot_failed` once
the restored stack passes the health checks in (d)(5). Rehearse the exact commands in the
throwaway container first.

If the `gzip -dc | psql` load is interrupted, `fermplot` is half loaded and the app
services are still stopped. Do not rerun the block from the top: the rename would fail
because `fermplot_failed` already exists, and it holds the only good copy. Run
`DROP DATABASE fermplot`, then only the `CREATE DATABASE` and `gzip -dc` steps, then
`up -d`.

[Data-volume snapshots and recovery](data-volume-recovery.md) covers scheduled snapshots,
backup alarms, and recovery of uploads and retained inputs.

---

## (j) Audit partitions

`audit_logs` is partitioned by `event_time`, with the monthly partitions the frozen
baseline attaches (2026-05 through 2026-08) plus `audit_logs_default`. Nothing creates
later months, so every row from 2026-09 onwards is stored in the default partition and
read through the parent table as usual. There is no per-month task to run here; the
shape and what changing it would take are in `docs/ops/audit-partitions.md`.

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
- **The Elastic IP is attached.** AWS bills an unattached Elastic IP by the hour, and a
  stop/start without an EIP leaves one behind. On the Mac, `aws ec2 describe-addresses`
  must show an `InstanceId` for `<alpha-origin-ip>` (`--region us-west-1`).
- **GitHub Actions never builds an image.** `.github/workflows/` holds only `ci.yml`, and
  `gh run list` shows no image build. Images come from `make publish-images` on the Mac.
  This protects the fleet's 2,000-minute cap.
- **Two EBS volumes**, 20 GB root and 40 GB data, and one S3 bucket under a 35-day
  lifecycle. Watch `df -h /srv/fermplot` and
  `aws s3 ls s3://fermplot-backups-<aws-account-id>/alpha/ --summarize --human-readable`. The
  [company-history corpus](company-history-corpus.md) costs about 11 MB of database per run, so the full 1,000 is
  10-11 GB of the data volume, and the nightly dump of it goes to S3 too. The
  retained-storage floor and allowance ([empty-database-bootstrap.md](empty-database-bootstrap.md)) come out of the same volume.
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

1. Point `app.fermplot.com` at this stack: either a proxied record to
   `<alpha-origin-ip>` with its own server block carrying the same
   `proxy_pass http://127.0.0.1:8080`, which needs an origin certificate covering the
   hostname (f), or a Cloudflare redirect to `https://alpha.fermplot.com`.
2. Decide the old personal-domain `app.` hostname at the same time; it should not outlive the rename.
3. Retire the legacy operational surfaces afterwards: `fermPlot_server/`, and the
   production regions of `fermPlot-infrastructure/ansible/playbook.yml`, which target
   only `test.*` hosts and were never rewritten for this box. Filed follow-up, not part
   of the cutover.

---

## (m) Access requests and invites

The public sign-up form (`/request-access`, `POST /api/auth/request-access`) writes an
`access_requests` row and emails `ACCESS_REQUEST_NOTIFY_TO` (`sophie@fermplot.com`).
Approval happens signed in, on `/admin/access-requests`
(`POST /api/access-requests/{id}/approve`), never from a link in the mail: a link that
approves on GET is one prefetcher or forwarded message away from approving by accident.
Approval creates the account, a workspace it administers, optional viewer access to the
shared example workspace and optional platform admin, then emails the requester a
single-use invite link (`/invite/accept?token=...`) that sets their password and signs
them in. Two settings shape what approval grants:

- `DEMO_WORKSPACE_SLUG` (default `demo-lab`) names the example workspace. Approval admits
  the new account to it as a `viewer`, so it can read the shared runs and change nothing;
  when no workspace has that slug the option grants nothing.
- `RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` (unset by default) gives the new workspace
  that retained-storage allowance with an audit row, once the capacity row exists
  (`docs/ops/retained-storage.md`). Unset, the workspace's response jobs fail
  `storage_refused` until an operator applies a plan for it.

**Alpha sends mail through SES.** Since 2026-10-09 alpha runs `EMAIL_BACKEND=ses` in
us-east-1, so the notification and every invite and reset message are sent. Sending is
best effort. If an invite email does not arrive, use `invite_url` from the approve
response or copy it from the review page after approving. The response also gives
`invite_expires_at`. With production JSON logging, `EMAIL_BACKEND=console` suppresses
delivery and logs only a suppression notice because invite links carry tokens.

### Sending through SES

See [SES recipient TLS](ses-delivery.md) for the delivery policy and rollout.

`EMAIL_BACKEND=ses` sends through Amazon SES with the instance profile's credentials, no
AWS keys on the box. The instance role carries a policy granting `ses:SendEmail` on the
`fermplot.com` identity **and** on the configuration set below (Terraform, PR #866), and
the sender (`EMAIL_FROM`) must be on that verified domain.

**Bounces and complaints are reported, not dropped.** Every send goes through the SES
configuration set `fermplot-beta`: the `fermplot.com` identity has it as its default, and
`EMAIL_SES_CONFIGURATION_SET=fermplot-beta` in `.env.prod` names it explicitly so a
future identity does not lose it. Its event destination publishes `BOUNCE`, `COMPLAINT`,
`REJECT`, `RENDERING_FAILURE` and `DELIVERY_DELAY` events to the SNS topic
`arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events`, which mails
`sophie@fermplot.com` (an email subscription; live only once the "AWS Notification -
Subscription Confirmation" mail has been confirmed). A hard bounce on an invite therefore
reaches the administrator even though the API answered 202. AWS also reviews bounce
handling first when deciding production access. Verify the wiring from the Mac:

```bash
aws sesv2 get-configuration-set-event-destinations --configuration-set-name fermplot-beta \
  --query 'EventDestinations[].{name:Name,enabled:Enabled,types:MatchingEventTypes}'
aws sns list-subscriptions-by-topic --topic-arn arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events \
  --query 'Subscriptions[].{endpoint:Endpoint,arn:SubscriptionArn}'   # "PendingConfirmation" until confirmed
aws iam get-role-policy --role-name fermplot-alpha-backup --policy-name <ses policy> \
  --query PolicyDocument.Statement[0].Resource        # both ARNs: the identity and the configuration set
```

The role policy must list the configuration-set ARN: SES authorises `SendEmail` against
every resource the call names, and a send routed through a set the role may not use is
refused with `AccessDeniedException`, which the mail module logs and swallows like any
other delivery failure. Every send goes through the set, so the bounce topic can be
exercised with `bounce@simulator.amazonses.com` as an approved
request's address.

**SES production access is granted in us-east-1** (case 178746847800447, review status
`GRANTED`, 50,000 messages a day), so invites and resets reach any address. `fermplot.com`
is verified there with DKIM, and the configuration set above lives there.
`aws sesv2 get-account --region us-east-1` reports `ProductionAccessEnabled` and
`Details.ReviewDetails.Status`. us-west-1 is still in the sandbox and sends nothing:
`AWS_REGION` stays `us-east-1` even though the box runs in us-west-1.

To re-send an invite, or give any existing account a set-password link, call
`POST /api/users/{user_id}/invite` as a platform admin; it returns the link and emails
it. Self-service reset: `/forgot-password` (`POST /api/auth/forgot-password`, always 202)
mails a one-hour, single-use link to `/reset-password?token=...`, which sets the
password and signs them in. Both links are bound to the password hash at issue time, so
issuing a new one does not retire an older unused one; setting the password does.

A backup restore (i) discards every account created after the backup, and with it the
user ID named by each outstanding invite and password-reset token, so those links stop
working. After a restore, ask any tester whose account was lost to request access again
and approve the new request. For an account that still exists, `/forgot-password` is the
recovery path for an expired, used, or superseded invite.

Schema changes do not touch accounts: a revision is applied to the existing data by
`alembic upgrade head` during a routine deploy (g), never by rebuilding the database.

The [privacy notice](https://fermplot.com/privacy) promises a reply to privacy requests
within 30 days and an email to account holders about large changes. No one owns those
duties yet. [Issue #731](https://github.com/sophieships/fermplot/issues/731) tracks them.
