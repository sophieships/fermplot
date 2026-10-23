# Production Deployment — `alpha.fermplot.com`

The deployment authority for FermPlot's one deployment, `alpha.fermplot.com`.
`docker/README.md` covers local Docker only. Host and AWS facts below were verified on
2026-09-23. Where a command needs a value that changes, the value is named; otherwise
the command is copy-pasteable. The service topology follows the current Compose files;
recheck host observations before a maintenance window.

Section letters (a)-(p) are referenced from other docs; keep them.

---

## (a) Topology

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
  EIP <origin-ip>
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
        |   fermplot-frontend (ghcr.io/sophieships/...-frontend)  |
        |   fermplot-backend  (ghcr.io/sophieships/...-backend)   |
        |   fermplot-worker   (same backend image)               |
        |   fermplot-response-runtime (same backend image)       |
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
              s3://fermplot-backups-695259538164/alpha/
```

The default stack has six services. The optional `exports` profile adds the
`export-worker` service (`ghcr.io/sophieships/fermplot-export`, published at the same
tag as the other two) and needs measured host capacity. The profile does not enable reports;
`FEATURE_REPORTS_ENABLED` does. See the
[export contract](../contracts/report-export.md) and [capability gates](workbench-capabilities.md).

Images are built on the Mac and pushed to GHCR; the box only pulls. GitHub Actions
never builds an image.

Access:

```bash
ssh fermplot-alpha           # user ubuntu, key ~/Documents/Credentials/fermPlot.pem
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
| Elastic IP | `<origin-ip>`, associated with the instance |
| Security group | `fermplot-alpha` |
| Root volume | gp3 20 GB |
| Data volume | gp3 40 GB, ext4, in `/etc/fstab` by UUID with `nofail`, mounted at `/srv/fermplot` |
| S3 bucket | `s3://fermplot-backups-695259538164`, us-east-1, versioning on, SSE-S3, block public access, lifecycle: current 35d / noncurrent 7d |
| IAM | role `fermplot-alpha-backup`, attached as the instance profile; no AWS keys on the box. Inline policies: `s3:PutObject` and `s3:ListBucket` on that bucket's `alpha/` prefix; `ses:SendEmail` as `noreply@fermplot.com` on the us-east-1 `fermplot.com` identity and `fermplot-beta` configuration set; `cloudwatch:PutMetricData` in namespace `fermplot/capacity` in any region, used by the capacity metrics and the backup heartbeat (added by hand, not in Terraform) |
| DNS | `alpha.fermplot.com` A -> `<origin-ip>`, **proxied** (orange cloud), Cloudflare zone `fermplot.com`; `beta.fermplot.com` is a Cloudflare 301 redirect to it |

`nofail` is required: without it a detached data volume stops the box booting into
anything reachable over SSH.

The instance, volumes, EIP, security group, role, SES and backup policies and the DNS
record are Terraform in `infra/alpha/`. State is local and outside the repository at
`~/.local/state/fermplot-alpha-infra/terraform.tfstate`; losing it orphans the resources.
`terraform.tfvars` is git-ignored and lives beside the state:

```bash
cd infra/alpha
cat > ~/.local/state/fermplot-alpha-infra/terraform.tfvars <<EOF
operator_cidr  = "<your address>/32"
ssh_public_key = "$(ssh-keygen -y -f ~/Documents/Credentials/fermPlot.pem)"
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
  `docker run --rm --entrypoint id ghcr.io/sophieships/fermplot-backend:latest`.
  Wrong ownership on `storage`, `storage/uploads` or `backend-data` makes the first
  upload fail with `EACCES`. `storage` is the mount, not `storage/uploads`: the
  retained-file exclusion locks are created beside `uploads`
  (`docs/ops/retained-storage.md`), so the parent must be writable too.
- `70:70` is `postgres` in `postgres:16-alpine`. That image's entrypoint chowns
  `PGDATA` itself, so this line is a precaution only.
- `corpus` is bind-mounted **read-only** at `/corpus`, so the container user does not
  matter, but `ubuntu` must own it because section (o) `rsync`s into it over `ssh`.
  Compose creates it root-owned on first `up` if missing; the stack starts either way,
  but the (o) copy fails until it is chowned.

### Capacity metrics

The box runs the CloudWatch agent with
`/opt/aws/amazon-cloudwatch-agent/etc/fermplot-capacity.json`. It publishes
`mem_available_percent` and `swap_used_percent` every five minutes in the
`fermplot/capacity` namespace, dimensioned by `InstanceId`, and starts on boot. The
`fermplot-alpha-backup` role's `fermplot-cloudwatch-capacity-metric` inline policy allows
`cloudwatch:PutMetricData` only in that namespace. Read this memory history alongside
the standard `AWS/EC2` CPU and credit metrics before reducing the instance size.

---

## (c) Publishing images (on the Mac)

```bash
cd ~/repos/fermplot-redesign
git checkout main && git pull
cp .env.publish.example .env.publish   # once; then set the production values
make publish-images
```

`make publish-images` refuses a dirty tree, a non-`main` branch, a local `main` behind
`origin/main`, a missing or CRLF `.env.publish`, and a `.env.publish` missing any
`NEXT_PUBLIC_*` name. `FORCE=1` overrides the tree checks and then deliberately does
**not** move `:latest`. It also refuses a commit without a successful `ci.yml` run on
`main` (push or dispatch) for that exact SHA, which `FORCE=1` does not override. Main
coalesces runs, so not every merged commit has one; publish the head of a green main run.
It builds `linux/arm64,linux/amd64` through the buildx builder
`fermplot-multiarch`, pushes `sha-<short>` for the backend, frontend and export images,
and moves `:latest` only after all three are pushed.

`NEXT_PUBLIC_*` values are compiled into the frontend bundle at publish time. Nothing in
`.env.prod` on the box can change them; changing one means a new publish.

One-time push credential, Sophie's login:

```bash
gh auth refresh -s write:packages,read:packages
gh auth token | docker login ghcr.io -u sophieships --password-stdin
```

Verify a publish is multi-arch:

```bash
docker manifest inspect ghcr.io/sophieships/fermplot-backend:latest | grep architecture
docker manifest inspect ghcr.io/sophieships/fermplot-frontend:latest | grep architecture
docker manifest inspect ghcr.io/sophieships/fermplot-export:latest | grep architecture
```

### Two-node builder: amd64 on the runner host

`fermplot-multiarch` has two nodes: the Mac builds `linux/arm64` natively and
`the runner host` (x86_64, over Tailscale SSH) builds `linux/amd64` natively. Under QEMU
on the Mac the amd64 `next build` took 72 minutes (2026-08-26), long enough for the
buildx client session to expire, after which the push loops on
`no active session ... context deadline exceeded`. With both legs native a frontend
publish takes minutes.

One-time setup on the Mac (`make publish-images` creates the builder if missing; these
commands add and pin the nodes):

```bash
docker buildx create --append --name fermplot-multiarch \
  --platform linux/amd64 ssh://sophie@<host>
# Pin the Mac node to arm64. Without this buildx still hands amd64 to the Mac's
# emulated leg, because that node advertises linux/amd64 too.
docker buildx create --name fermplot-multiarch --node fermplot-multiarch0 \
  --platform linux/arm64 desktop-linux
docker buildx inspect --bootstrap fermplot-multiarch   # both nodes "running"
```

The box needs no GHCR login: registry credentials travel from the Mac's docker config
through the build session. The daemon must be reachable as
`docker -H ssh://sophie@<host> info`; check that first when the node shows
`inactive`. Prove routing with a throwaway build; the amd64 line must print the box's
CPU, not `VirtualApple`:

```bash
printf 'FROM alpine:3.20\nRUN grep -m1 "model name" /proc/cpuinfo || uname -m\n' > /tmp/Dockerfile.route
docker buildx build --builder fermplot-multiarch --platform linux/amd64,linux/arm64 \
  --no-cache --progress=plain /tmp
```

If the push stalls on `no active session`, kill the client and re-run
`make publish-images`: the built layers are still in the builder's cache, so the re-run
hits `CACHED` on both `next build` legs and only pushes.

Docker Desktop gives the Mac node as many CPUs as its VM has (Settings > Resources); a
2-CPU VM made even the native arm64 leg take about 10 minutes.

---

## (d) First deploy

### 1. GHCR login on the box

The box pulls with a read-only classic PAT (`read:packages`, no expiry) that lives only
on the Mac. Pipe it over SSH so it never reaches a shell history, a file on the box, or
this repository:

```bash
ssh fermplot-alpha 'docker login ghcr.io -u sophieships --password-stdin' \
  < ~/Documents/Credentials/fermplot-ghcr-pat.txt
```

### 2. Sync the deploy directory

From the repo root on the Mac. These are the only files the box needs:

```bash
cd ~/repos/fermplot-redesign
rsync -av --relative \
  ./docker-compose.base.yml \
  ./docker-compose.prod.yml \
  ./docker/nginx/nginx.conf.template \
  ./docker/nginx/entrypoint.sh \
  ./scripts/ops/pg-backup-to-s3.sh \
  fermplot-alpha:/srv/fermplot/deploy/
```

`--relative` preserves `docker/nginx/...` and `scripts/ops/...` under the destination;
the compose file bind-mounts the two nginx files by relative path, so a flattened copy
starts an nginx container with no config.

Re-run this after every merge that changes a compose file or the nginx template.

The production stack runs one API process and one ingestion worker from the same
backend image. The worker waits for the API health check, so the entrypoint has applied
migrations and readiness checks before it claims jobs. The API, ingestion worker and
response runtime bind the same `/srv/fermplot/storage` parent at `/app/storage`, with
uploads under it. Default connection ceilings are 10 for the API and 3 for the worker;
the response runtime adds four unpooled connections and the optional export worker
adds two. `make ci-compose` renders the production overlays and enforces the shared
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
IMAGE_TAG=sha-<short>
DEMO_USER_EMAIL=demo@fermplot.com
EMAIL_BACKEND=ses
AWS_REGION=us-east-1
JWT_ACCESS_TTL_SECONDS=3600
RATE_LIMIT_ACCESS_REQUEST=1/minute

FEATURE_PLANNING_ENABLED=true
FEATURE_RESPONSES_ENABLED=true
FEATURE_ARTIFACTS_ENABLED=true
FEATURE_REPORTS_ENABLED=true
FEATURE_AGENT_ACCESS_ENABLED=true
FEATURE_SCREENING_ENABLED=true

POSTGRES_DB=fermplot
POSTGRES_USER=fermplot
POSTGRES_PASSWORD=<owner password>

DATABASE_URL=postgresql+psycopg://fermplot_app:<app password>@db:5432/fermplot
MIGRATION_DATABASE_URL=postgresql+psycopg://fermplot:<owner password>@db:5432/fermplot

UPLOAD_STORAGE_DIR=/app/storage/uploads
RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592
DEMO_WORKSPACE_SLUG=alpha-studies
```

`IMAGE_TAG` is never blank. `make publish-images` moves `:latest` and the backend
entrypoint runs `alembic upgrade head`, so an unpinned stack migrates the database on
whatever `pull` happens next.

Alpha enables all six workbench capabilities (`docs/ops/workbench-capabilities.md`).
Artifacts, boards, templates and screening run inside the default six containers.
Reports publish with the flag alone; PDF and HTML export needs the `exports` profile,
which is off, so export requests stay queued. Mint agent credentials with short
lifetimes. `EMAIL_BACKEND=ses` sends mail through SES in us-east-1 (m).

Five values fail without naming themselves when wrong:

- **`ALLOWED_ORIGINS` must contain `https://alpha.fermplot.com`.** Besides CORS,
  `TrustedOriginMiddleware` (`backend/app/middleware/trusted_origin.py`) uses it as the
  CSRF trusted set for every `POST`, `PUT`, `PATCH` and `DELETE`, including
  `/api/auth/login`, `logout` and `refresh` and every state-changing request from the
  study adapter (p), which sends `Origin: <base-url>`. A wrong origin fails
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
ssh fermplot-alpha
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

`--env-file .env.prod` is required: `env_file:` populates containers but is never read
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
# On the box. Six default containers, all Up; backend and frontend also "(healthy)".
# A deliberately enabled exports profile adds its seventh container.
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

Prove the real client IP survives both proxy hops. The rate limiter buckets on it; if
it is wrong, every visitor shares one bucket:

```bash
curl -sS -X POST https://alpha.fermplot.com/api/auth/login \
  -H 'Content-Type: application/json' -H 'Origin: https://alpha.fermplot.com' \
  -d '{"email":"nobody@example.com","password":"wrong"}'          # 401
docker logs --tail 20 fermplot-backend | grep 'Sign-in refused'
# The address logged must be your public IP, not 127.0.0.1 or a 172.x docker address.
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
`--workspace-slug alpha-studies --workspace-name "Example experiments"`, then continue with (p).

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
corpus is section (o) and needs the metric catalog of section (n) first.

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
account with a password, a platform role or another membership. The backend applies
the same check on every demo request: if anyone later grants the account more than
`viewer` on one workspace, `/api/auth/demo` answers `503` and the login page hides
the button. `GET https://alpha.fermplot.com/api/auth/demo` answering
`{"available":true}` is the check that the entry works.

Demo sessions cannot be renewed after `DEMO_SESSION_HOURS` (default 4), each visitor
address (each /64 for IPv6) has its own rate budget, and `/forgot-password` never mails
the demo address. The worker deletes revoked, expired and over-cap session rows every
`SESSION_PURGE_INTERVAL_SECONDS` (default 3600).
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
`X-Auth-User-Service-Key`; not a normal API token, and not the global API key:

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

```bash
scp docker/nginx/app-vhost.example.conf fermplot-alpha:/tmp/
ssh fermplot-alpha '
  sudo install -m 644 /tmp/app-vhost.example.conf /etc/nginx/sites-available/alpha.fermplot.com &&
  sudo ln -sfn /etc/nginx/sites-available/alpha.fermplot.com /etc/nginx/sites-enabled/alpha.fermplot.com &&
  sudo nginx -t && sudo systemctl reload nginx'
```

`nginx -t` before every reload: a reload with a broken config leaves the old workers up.

### DNS and zone mode

Cloudflare zone `fermplot.com`: A record `alpha` -> `<origin-ip>`, **Proxied**. Then
SSL/TLS > Overview > **Full (strict)**. Full (strict) is what makes the origin certificate
matter; "Flexible" sends plaintext to the box and "Full" accepts any certificate.

```bash
dig +short alpha.fermplot.com          # Cloudflare anycast addresses, not <origin-ip>
curl -sSI https://alpha.fermplot.com/   # 200, server: cloudflare
```

`dig` returning the Elastic IP means the record is grey-clouded. Fix that first: the
origin certificate is not publicly trusted, so a browser reaching the box directly gets
a certificate error.

---

## (g) Routine deploy

After a merge to `main`, publish, then pin the box to the `sha-<short>` tag the publish
printed:

```bash
# Mac
cd ~/repos/fermplot-redesign && git checkout main && git pull && make publish-images

# box
ssh fermplot-alpha 'cd /srv/fermplot/deploy \
  && sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=sha-<short>/" .env.prod \
  && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull \
  && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d'
```

Then the health checks in (d)(5). Re-run the rsync in (d)(2) if the merge touched
`docker-compose.*.yml` or `docker/nginx/*`. If it touched
`docker/nginx/app-vhost.example.conf`, also reinstall the host vhost with the commands in
(f) "Host vhost": the rsync updates only the deploy directory, and the host nginx keeps
serving the old server block from `/etc/nginx` until it is reinstalled and reloaded.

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

For the scientific-data release from the frozen baseline, use the explicit
[2026-09-05 rehearsal and maintenance procedure](scientific-data-rollout-20260905.md)
before the ordinary restart flow below. Workbench changes also use the current
[drained maintenance and storage procedure](scientific-workbench-rollout.md).

A whole-table `UPDATE` can approach twice the affected table+index size while old
row versions remain, plus WAL and any new-column growth. Reserve and measure that
peak on a restored populated copy; `max_wal_size` is a checkpoint target, not a hard
ceiling. For a reviewed gp3 expansion, confirm the volume and device with `lsblk -f`
and `findmnt /srv/fermplot`, run `aws ec2 modify-volume --volume-id VOLUME_ID --size SIZE_GIB`,
and wait for the modification to reach `optimizing` or `completed`. For an ext4
filesystem on the whole device, run `sudo resize2fs /dev/nvme1n1`; if `lsblk` shows
partition 1, run `sudo growpart /dev/nvme1n1 1` then
`sudo resize2fs /dev/nvme1n1p1` instead. Substitute the verified device and partition,
then check `df -h /srv/fermplot`. Volume growth cannot be reversed in place.

Migration history is append-only from the frozen baseline `pre_user_20260827_01`
(`docs/pre-v0-1-migration-policy.md`). A merge that carries a new Alembic revision
deploys with the same commands: the backend entrypoint runs `alembic upgrade head`
against the existing data before the API starts. Before that deploy:

1. Take a backup (i). It is the only reversal of a migration.
2. Read the revision for anything that locks `measurements` for long: a plain
   `CREATE INDEX` on a populated `measurements` blocks writes for minutes. Build such indexes
   with `postgresql_concurrently=True` inside `op.get_context().autocommit_block()`.
3. After `up -d`, confirm the stamp and the health checks in (d)(5):

```bash
ssh fermplot-alpha 'docker exec fermplot-db psql -U fermplot -d fermplot -Atc "select version_num from alembic_version"'
```

The frozen baseline is the schema `beta.fermplot.com` ran on 2026-08-27. Never edit
`alembic_version` by hand: a database stamped with a revision the deployed image does
not know is refused at startup.

---

## (h) Rollback

Pin the previous tag:

```bash
ssh fermplot-alpha
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml images  # what is running now
sed -i 's/^IMAGE_TAG=.*/IMAGE_TAG=sha-<short>/' .env.prod
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

`sha-<short>` is the short commit the image was published from; every publish pushes
one. `docker buildx imagetools inspect ghcr.io/sophieships/fermplot-backend:sha-<short>`
confirms a tag exists before you pin it.

**Rolling code back does not roll the schema back.** The baseline refuses downgrades, so
a rollback across a revision bump also means restoring the database from (i). Check
`docker logs fermplot-backend | grep -i alembic` on the deploy being backed out before
assuming a code-only rollback is enough.

---

## (i) Backups and restore

**Backups run on the box.** `scripts/ops/pg-backup-to-s3.sh` pipes
`pg_dump | gzip | aws s3 cp -` to `s3://fermplot-backups-695259538164/alpha/<UTC date>.sql.gz`,
logging to `/var/log/fermplot-backup.log`. It needs no AWS keys: the instance profile
`fermplot-alpha-backup` carries `s3:PutObject` and `s3:ListBucket` on that bucket and no
`s3:GetObject`. Versioning keeps an overwritten object for 7 days; the lifecycle rule
expires current objects at 35.

Install (the script is synced to the box by (d)(2)):

```bash
ssh fermplot-alpha
sudo touch /var/log/fermplot-backup.log && sudo chmod 640 /var/log/fermplot-backup.log
sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh     # run once by hand first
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

**A failed or missed backup raises an alarm.** After `aws s3 ls` finds the uploaded
object, the script publishes `backup_succeeded` = 1 (namespace `fermplot/capacity`,
dimension `Prefix=alpha`, us-east-1); a failed dump, upload or check publishes nothing
and the script exits 1. The existing `fermplot-cloudwatch-capacity-metric` policy already
allows this, so the role needs no IAM change. The us-east-1 alarm
`fermplot-backup-missed` goes to `ALARM` after 26 hours with no heartbeat and notifies
the SNS topic `fermplot-ses-events`, which mails `sophie@fermplot.com` (see (m)). CloudWatch
alarms notify only a topic in their own region, which is why the heartbeat goes to
us-east-1. The topic's policy admitted only SES, so it also names this alarm. Run the
script once first: with no heartbeat at all the alarm fires within the hour. Create or
update both from the Mac; rerunning replaces them:

```bash
aws sns set-topic-attributes --region us-east-1 \
  --topic-arn arn:aws:sns:us-east-1:695259538164:fermplot-ses-events --attribute-name Policy \
  --attribute-value '{"Version":"2012-10-17","Statement":[
    {"Sid":"AllowSESPublish","Effect":"Allow","Principal":{"Service":"ses.amazonaws.com"},"Action":"sns:Publish","Resource":"arn:aws:sns:us-east-1:695259538164:fermplot-ses-events","Condition":{"StringEquals":{"AWS:SourceAccount":"695259538164"}}},
    {"Sid":"AllowBackupAlarm","Effect":"Allow","Principal":{"Service":"cloudwatch.amazonaws.com"},"Action":"sns:Publish","Resource":"arn:aws:sns:us-east-1:695259538164:fermplot-ses-events","Condition":{"ArnEquals":{"AWS:SourceArn":"arn:aws:cloudwatch:us-east-1:695259538164:alarm:fermplot-backup-missed"}}}]}'
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-backup-missed \
  --alarm-description "No verified alpha backup in 26 hours (scripts/ops/pg-backup-to-s3.sh)" \
  --namespace fermplot/capacity --metric-name backup_succeeded --dimensions Name=Prefix,Value=alpha \
  --statistic Sum --period 3600 --evaluation-periods 26 --datapoints-to-alarm 26 \
  --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events \
  --ok-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events
aws cloudwatch describe-alarms --region us-east-1 --alarm-names fermplot-backup-missed \
  --query 'MetricAlarms[].{state:StateValue,missing:TreatMissingData}'
```

Rehearse the alarm by commenting out the cron entry, waiting 26 hours past the last
heartbeat for the `ALARM` mail, then restoring the entry and running the script once by
hand, which returns the alarm to `OK`. `aws cloudwatch set-alarm-state --region us-east-1
--alarm-name fermplot-backup-missed --state-value ALARM --state-reason rehearsal` tests
only the mail route.

Confirm the schedule and that objects are arriving:

```bash
sudo crontab -l | grep pg-backup
aws s3 ls s3://fermplot-backups-695259538164/alpha/ --human-readable | tail -7
```

**Restore rehearsal runs on the Mac**, not on the box. The instance profile is write-only
on purpose: `aws s3 cp` *down* returns `AccessDenied` there, and granting `s3:GetObject`
would let a compromised box read its own backup history. The Mac's `aws` is
authenticated as `arn:aws:iam::695259538164:user/<user>`.

```bash
cd ~/repos/fermplot-redesign
./scripts/ops/pg-restore-rehearsal.sh
```

It downloads the newest `alpha/*.sql.gz`, checks the gzip stream, starts a throwaway
`postgres:16-alpine`, creates the `fermplot` and `fermplot_app` roles the dump's
`OWNER`/`GRANT` statements name (a plain `pg_dump` carries no `CREATE ROLE`), restores
with `ON_ERROR_STOP=1`, prints row counts for `users`, `workspaces` and `runs`, and
removes the container on exit, success or failure. Non-zero exit means the backup is not
usable.

Rehearse at least quarterly, and before any migration that is not trivially reversible.

**Restoring for real** is destructive:

```bash
# on the box, with the stack stopped except the database
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  stop backend worker response-runtime export-worker frontend nginx
# copy the chosen dump up from the Mac (the box cannot fetch it):
#   scp <dump>.sql.gz fermplot-alpha:/tmp/
gzip -dc /tmp/<dump>.sql.gz | docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

Restore into a freshly created database rather than over a populated one, and rehearse
the exact command in the throwaway container first.

**Uploads are not in these backups.** `/srv/fermplot/storage/uploads` holds the source
files behind every ingested run and is protected only by living on the EBS volume. An
EBS snapshot of the data volume covers it; take one before anything that touches the
volume.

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

**Six default containers:**

| Container | Image |
| --- | --- |
| `fermplot-backend` | `ghcr.io/sophieships/fermplot-backend` |
| `fermplot-worker` | `ghcr.io/sophieships/fermplot-backend` |
| `fermplot-response-runtime` | `ghcr.io/sophieships/fermplot-backend` |
| `fermplot-frontend` | `ghcr.io/sophieships/fermplot-frontend` |
| `fermplot-nginx` | `nginx:alpine` |
| `fermplot-db` | `postgres:16-alpine` |

The optional `exports` profile adds the `export-worker` service using the export image.
Production does not set its `container_name`, so Compose generates a name from the
project, service and instance number. Identify it by the `export-worker` service in
`docker compose ps`, rather than expecting a fixed container name.
Other unexpected containers (a second stack from an `up` in the wrong directory, a `postgres` started for inspection) are a bug or a cost.

- **Host nginx runs, from systemd.** `sudo ss -tlnp | grep -v 127.0.0.1` shows only
  `:22`, `:80`, `:443`. Port 8080 is bound to `127.0.0.1` only.
- **Instance type is `t4g.medium`.**
- **The Elastic IP is attached.** AWS bills an unattached Elastic IP by the hour, and a
  stop/start without an EIP leaves one behind. On the Mac, `aws ec2 describe-addresses`
  must show an `InstanceId` for `<origin-ip>` (`--region us-west-1`).
- **GitHub Actions never builds an image.** `.github/workflows/` holds only `ci.yml`, and
  `gh run list` shows no image build. Images come from `make publish-images` on the Mac.
  This protects the fleet's 2,000-minute cap.
- **Two EBS volumes**, 20 GB root and 40 GB data, and one S3 bucket under a 35-day
  lifecycle. Watch `df -h /srv/fermplot` and
  `aws s3 ls s3://fermplot-backups-695259538164/alpha/ --summarize --human-readable`. The
  company-history corpus (o) costs about 11 MB of database per run, so the full 1,000 is
  10-11 GB of the data volume, and the nightly dump of it goes to S3 too. The
  retained-storage floor and allowance (p) come out of the same volume.
- **Prune after a few deploys.** Superseded image layers accumulate on the 20 GB root
  volume: `docker image prune -f` (never `-a` while a rollback tag matters, and never
  `docker system prune --volumes`).

---

## (l) `app.fermplot.com` cutover

Not scheduled; only after Sophie approves go-live.

**No data migrates.** The legacy Dash app had its own store and carried no users.

1. Point `app.fermplot.com` at this stack: either a proxied record to
   `<origin-ip>` with its own server block carrying the same
   `proxy_pass http://127.0.0.1:8080`, which needs an origin certificate covering the
   hostname (f), or a Cloudflare redirect to `https://alpha.fermplot.com`.
2. Decide `app.<legacy>.com` at the same time; it should not outlive the rename.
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
best effort: the approve response still carries `invite_url` and `invite_expires_at`,
and the review page shows the link after approving, to forward by hand when a message
does not arrive. `EMAIL_BACKEND=console` writes messages to the backend log
(`docker logs fermplot-backend`) instead of sending them.

### Sending through SES

`EMAIL_BACKEND=ses` sends through Amazon SES with the instance profile's credentials, no
AWS keys on the box. The instance role carries a policy granting `ses:SendEmail` on the
`fermplot.com` identity **and** on the configuration set below (Terraform, PR #866), and
the sender (`EMAIL_FROM`) must be on that verified domain.

**Bounces and complaints are reported, not dropped.** Every send goes through the SES
configuration set `fermplot-beta`: the `fermplot.com` identity has it as its default, and
`EMAIL_SES_CONFIGURATION_SET=fermplot-beta` in `.env.prod` names it explicitly so a
future identity does not lose it. Its event destination publishes `BOUNCE`, `COMPLAINT`,
`REJECT`, `RENDERING_FAILURE` and `DELIVERY_DELAY` events to the SNS topic
`arn:aws:sns:us-east-1:695259538164:fermplot-ses-events`, which mails
`sophie@fermplot.com` (an email subscription; live only once the "AWS Notification -
Subscription Confirmation" mail has been confirmed). A hard bounce on an invite therefore
reaches the administrator even though the API answered 202. AWS also reviews bounce
handling first when deciding production access. Verify the wiring from the Mac:

```bash
aws sesv2 get-configuration-set-event-destinations --configuration-set-name fermplot-beta \
  --query 'EventDestinations[].{name:Name,enabled:Enabled,types:MatchingEventTypes}'
aws sns list-subscriptions-by-topic --topic-arn arn:aws:sns:us-east-1:695259538164:fermplot-ses-events \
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

Schema changes do not touch accounts: a revision is applied to the existing data by the
entrypoint's `alembic upgrade head` during a routine deploy (g), never by rebuilding the
database.

---

## (n) Metric catalog

The bioprocess metric catalog (`measurement_types`) is global reference data, identical
in every environment. Ingestion resolves every CSV column against it, so an empty
catalog is a fault, not a degraded mode: `MetricResolver` matches nothing, normalize
skips every parsed row, curate writes nothing, and `POST /api/runs/compare` returns
`series: []`.

The container seeds the catalog on every start, through `MIGRATION_DATABASE_URL` when
one is configured, before the readiness probe, and `app.db.workspace_readiness` refuses
to boot on an empty catalog and prints the row count. The steps below are the recovery
path for a database that took uploads against an empty catalog.

Every command runs from the deploy directory on the box. Once per shell:

```bash
ssh fermplot-alpha
cd /srv/fermplot/deploy
alias dcp='docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml'
```

### 1. Verify

```bash
# Catalog size. 0 is the fault; a healthy catalog has ~30 rows.
dcp exec -T backend python -c \
  "from app.db.database import engine;from sqlalchemy import text;print(engine.connect().execute(text('SELECT count(*) FROM measurement_types')).scalar_one())"

# Ingestion outcome across the workspace. rows_normalized = 0 with rows_parsed > 0
# is the same fault seen from the other end.
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT status, count(*) FROM ingestion_jobs GROUP BY status;
   SELECT count(*) AS normalized FROM measurements_normalized;
   SELECT count(*) AS curated FROM measurements;
   SELECT count(*) FILTER (WHERE measurement_type_id IS NULL) AS unmapped, count(*) AS mappings FROM metric_mappings;"
```

The startup log carries the same numbers:

```bash
dcp logs backend | grep -E 'metric catalog|Metric catalog'
```

### 2. Seed the catalog

Idempotent upsert; safe to re-run. `fermplot_app` holds write privileges on
`measurement_types` once `REPAIR_APP_DB_ROLE=1` has run, but seed through the owner DSN
so the command does not depend on that repair:

```bash
dcp exec -T -e DATABASE_URL="$MIGRATION_DATABASE_URL" backend \
  python -m app.db.seeds.runner metrics
```

Without an owner DSN in the environment, the plain form uses the runtime DSN:

```bash
dcp exec -T backend python -m app.db.seeds.runner metrics
```

Re-verify with the count from step 1.

### 3. Re-ingest the uploads that produced nothing

The uploaded CSVs are still on the `uploads` volume, so the data is recovered by
re-running the pipeline. Preview first:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace alpha-studies --dry-run
```

It lists every time-series data source in that workspace with no
`measurements_normalized` rows (assay sources are excluded; see the ingestion-worker
contract). Drop `--dry-run` to write:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace alpha-studies
```

Each data source commits on its own and each line reports the curated row count, so one
unreadable source does not discard the rest. The sweep is idempotent (a second run finds
nothing) and refuses to run while the catalog is empty. Repeat for any other workspace
(`--workspace default`).

Re-running the pipeline also refreshes `run_start_ts_utc` / `run_end_ts_utc`, so the
Start and End columns on the run list populate.

For a single data source with an operator signed in, the HTTP route does the same:

```
POST /api/ingestions/{data_source_id}/reprocess
  X-Api-Key: ...            (or a session cookie)
  X-Workspace-ID: ...       (workspace technician or above)
```

### 4. Confirm the recovery

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(*) AS curated FROM measurements;
   SELECT status, count(*) FROM ingestion_jobs GROUP BY status;
   SELECT count(*) FILTER (WHERE run_start_ts_utc IS NULL) AS runs_without_bounds FROM runs;
   SELECT status, count(*) FROM uploaded_files GROUP BY status;"
```

`measurements` must be non-zero, `ingestion_jobs` must hold no `failed` rows for the
recovered sources, and `runs_without_bounds` must be 0. Then open `/analytics/compare`,
pick two runs and Relative time: the chart draws. An upload that maps no column
finishes `failed` with the reason on the job, the upload row, and the Data Library.

---

## (o) The 1,000-run company-history corpus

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
   corpus and the retained-storage floor and allowance (p). Check what is free, then
   grow the EBS volume (g) or load a subset with `--limit`.

   ```bash
   ssh fermplot-alpha 'df -h /srv/fermplot'
   ```

2. **The workspace exists and is active.** `app.db.ensure_demo_workspace` does that, and
   step (e) has already run it. The loader refuses an archived or quarantined workspace.
3. **The metric catalog is seeded (section (n)).** The loader resolves every corpus
   column to a metric before writing and refuses if the catalog is empty, naming the
   seed command. The container seeds it at start; verify with (n) step 1 anyway.
4. **The corpus staging directory exists and `ubuntu` can write it.** Compose creates
   `/srv/fermplot/corpus` root-owned on first `up`, which `rsync` cannot write into:

   ```bash
   ssh fermplot-alpha 'sudo mkdir -p /srv/fermplot/corpus && sudo chown ubuntu:ubuntu /srv/fermplot/corpus && ls -ld /srv/fermplot/corpus'
   ```

   The container only reads it (`:ro`). The mount and the command exist on the box only
   after the current `docker-compose.prod.yml` has been synced and the backend
   container recreated (`up -d`; a running container never gains a volume) with an
   image that contains `app.db.load_demo_corpus`. Both are an ordinary deploy (g).

**Run it from the Mac as one command:**

```bash
cd ~/repos/fermplot-redesign/backend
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
write nothing), `--limit N` (load the first N runs and stop, still resumable),
`--progress-every N`, `--timezone`. Exit codes: `0` loaded, `1` some runs failed and the
ledger is resumable, `2` it could not start.

Everything loaded is synthetic. Program, site, scale, organism, and product are stored
in `run_metadata`, which is where `GET /api/runs` and `/api/runs/facets` read the Runs
table's Program / Site / Scale columns from.

### Repairing a corpus loaded before absolute timestamps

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

### Rebasing a corpus that starts at load time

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

---

## (p) Bootstrapping an empty database

A fresh database migrates from empty to head in the backend entrypoint, which also seeds
the metric catalogue, so (n) does not apply. Experiments and Results need the steps
below after the administrator and `alpha-studies` workspace exist (e). Every command
runs from the deploy directory on the box:

```bash
fp() { docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml "$@"; }
```

### 1. Canonical units

The metric seed does not set canonical units; without them the pilot plan in step 3
does not validate. `scp` `docs/ops/canonical-unit-plan-20260905.json` to the box, then
preview and apply:

```bash
docker cp canonical-unit-plan-20260905.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.adopt_canonical_units --plan /tmp/canonical-unit-plan-20260905.json --actor "Sophie"
fp exec backend python -m app.db.adopt_canonical_units --plan /tmp/canonical-unit-plan-20260905.json --actor "Sophie" --apply
```

The commands need the owner DSN; if the container's `DATABASE_URL` is the restricted
application role, pass `-e DATABASE_URL="$MIGRATION_DATABASE_URL"` to `exec`.

### 2. Retained storage

With responses enabled, every upload and every corpus load refuses with
`retained_capacity_unconfigured` until a capacity plan is applied for the workspace.
Apply the first plan for `alpha-studies`: it creates the deployment capacity row. Every
workspace approved after that gets `RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES=8589934592`
(8 GiB) automatically, with an audit row, and `DEMO_WORKSPACE_SLUG=alpha-studies` admits
each new account to the example studies as a viewer (m). A workspace approved before the
capacity row existed has no budget; apply a plan for it the same way.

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

The floor can never be lowered once applied. Each response attempt reserves 2 GiB and
two run concurrently, so an allowance under about 5 GiB refuses the first recompute with
`storage_refused`. A 3 GiB floor and 8 GiB allowance worked on the local stack.

### 3. Pilot catalogue plan

Response previews and recomputes refuse with `pilot_plan_inactive` until a reviewed plan
is registered and activated (`docs/ops/pilot-catalogue.md`). A plan is bound to the
catalogue digest, so generate it against the deployed catalogue rather than reusing a
file written for another image.

```bash
fp exec backend python -m app.db.pilot_catalogue                       # snapshot and digest
docker cp pilot-plan.json "$(fp ps -q backend)":/tmp/
fp exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "Sophie"
```

Rate-type responses also need #850. A workspace admin can release withheld pH and OD600
observations only after the plan approves them as dimensionless
(`docs/ops/pilot-catalogue.md`, "Approving pH and OD600 as unitless").

Any later image whose metric catalogue differs stales the registration and withholds
every series ingested under the old catalogue (#858). After such a deploy: regenerate,
register and activate the plan, then run the repair in `docs/ops/scientific-readiness.md`.

### 4. Corpus

Generate on the Mac from the same commit as the deployed image:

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

To reload a regenerated corpus into a workspace that already holds an older one, add
`--replace` to both commands (dry run first). It archives the old workspace as
`alpha-studies-retired-<YYYYMMDD>` and loads into a fresh `alpha-studies` that takes over the
name and members (`docs/company-scale-synthetic-data.md`, "Replacing a loaded corpus"). Then
run step 5 with a new journal file.

### 5. Studies

From the Mac, against the public URL, with a credentials file holding the administrator
login (mode 600, outside the repository):

```bash
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.adapt_demo_studies --base-url https://alpha.fermplot.com \
  --credentials /private/operator/alpha-login.json --workspace alpha-studies \
  --studies generated-data/alpha_studies/studies.json --output /private/operator/alpha-study-plan.json
```

The adapter talks only HTTP, but it imports a module that refuses to load without
`DATABASE_URL`, so the placeholder above is enough and is never connected to.

Review the plan, then repeat with `--apply --journal /private/operator/alpha-study-journal.json`.
After the last study, `--apply` checks that every declared study exists with all its runs
bound and fails otherwise. Repeat with `--verify` in place of `--output` to run that check
alone.
The adapter's user agent is `fermplot-alpha-study-adapter/1`. If Cloudflare challenges
it, add a WAF skip rule for the operator address or run the adapter on the box against
`http://127.0.0.1:8080` with a matching `ALLOWED_ORIGINS` entry.

The local run produced nine studies and 370 response cells, none unresolved.

### 6. Acceptance

- Sign in; the workspace picker shows Example experiments.
- A run from each organism family draws its chart panels; the Data tab shows no
  `unit evidence unreviewed` notice.
- Compare three runs; event bands draw (#856).
- A designed study opens; the Results table, summary plot and design matrix fill.
- Run header → Export bundle downloads.
- Upload one small CSV and open the resulting run.
