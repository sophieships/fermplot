# Production Deployment — `beta.fermplot.com`

The sole deployment authority for the FermPlot redesign. `docker/README.md` covers
local Docker only and points here for anything that touches the box.

Every fact below was verified live on 2026-08-22 against the running instance, the
AWS account, and this tree. Where a command needs a value that changes, the value
is named; where it does not, the command is copy-pasteable as written.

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
  EC2 i-0ab27fa9e27c069f1  (t4g.medium, arm64, us-east-1a, Ubuntu 22.04)
  EIP <origin-ip>
        +--------------------------------------------------------+
        | host nginx (systemd, apt)                              |
        |   beta.fermplot.com :443  <- docker/nginx/app-vhost...  |
        |     ssl_certificate /etc/ssl/cloudflare/fermplot.pem   |
        |     real_ip_header CF-Connecting-IP                    |
        |     proxy_pass -> 127.0.0.1:8080                       |
        |   app.fermplot.com / app.<legacy>.com  (LEGACY,      |
        |     certbot-managed, Dash app stopped - leave alone)   |
        +---------------------------|----------------------------+
                                    | 127.0.0.1:8080
        +---------------------------v----------------------------+
        | docker compose, /srv/fermplot/deploy                   |
        |                                                        |
        |   fermplot-nginx   (nginx:alpine)  :80 in-network      |
        |        |  /  -> frontend:3000                          |
        |        |  /api/ -> backend:8000                        |
        |   fermplot-frontend (ghcr.io/sophieships/...-frontend)  |
        |   fermplot-backend  (ghcr.io/sophieships/...-backend)   |
        |   fermplot-db       (postgres:16-alpine)               |
        +---------------------------|----------------------------+
                                    | bind mounts
        +---------------------------v----------------------------+
        | EBS gp3 20 GB vol-0160b910217317e1a -> /srv/fermplot   |
        |   pgdata/  uploads/  backend-data/  deploy/            |
        +--------------------------------------------------------+
                                    | nightly pg_dump, instance profile
                                    v
              s3://fermplot-backups-695259538164/beta/
```

Images are built on the Mac and pushed to GHCR; the box only ever pulls. GitHub
Actions never builds an image.

Access:

```bash
ssh fermPlot_11.29.23        # user ubuntu, key ~/Documents/Credentials/fermPlot.pem
```

`ubuntu` is in the `docker` group, so `docker` needs no `sudo`.

---

## (b) One-time host prep

Already on the box before this runbook existed, and not to be re-done:

- nginx from apt, run by systemd. `sites-enabled/` carries the legacy vhosts
  `app.fermplot.com` and `app.<legacy>.com`, certbot-managed. **Leave them
  alone.** They front the legacy Dash app, which is stopped; their certs still
  renew and touching them is how the box loses port 443.
- Docker 29.1.3 with Compose v5.5.0.
- `aws-cli` v1.

Done in 4.0, also once, also not to be re-done:

| Thing | Value |
| --- | --- |
| Elastic IP | `<origin-ip>`, associated with `i-0ab27fa9e27c069f1` |
| Instance type | resized `t4g.small` -> `t4g.medium` (stop, modify, start; EIP first so the address survives the stop) |
| Data volume | gp3 20 GB `vol-0160b910217317e1a`, ext4, in `/etc/fstab` by UUID with `nofail`, mounted at `/srv/fermplot` |
| S3 bucket | `s3://fermplot-backups-695259538164`, us-east-1, versioning on, SSE-S3, block public access, lifecycle: current 35d / noncurrent 7d |
| IAM | role `fermplot-beta-backup`, inline policy `fermplot-backups-write-only` (`s3:PutObject`, `s3:ListBucket` on that bucket only), attached as the instance profile — there are no AWS keys on the box |
| DNS | `beta.fermplot.com` A -> `<origin-ip>`, **proxied** (orange cloud), Cloudflare zone `fermplot.com` |

`nofail` matters: without it a detached data volume makes the box fail to boot
into anything you can SSH to.

### Data directory ownership

The three data directories are bind-mounted into containers that run as
non-root, and a container cannot chown its own mount. Do this once, on the host:

```bash
ssh fermPlot_11.29.23 'sudo mkdir -p /srv/fermplot/{pgdata,uploads,backend-data,deploy,corpus} \
  && sudo chown 999:999 /srv/fermplot/uploads /srv/fermplot/backend-data \
  && sudo chown 70:70   /srv/fermplot/pgdata \
  && sudo chmod 700     /srv/fermplot/pgdata \
  && sudo chown ubuntu:ubuntu /srv/fermplot/corpus \
  && ls -ln /srv/fermplot'
```

- `999:999` is `appuser:appgroup` in the backend image (`docker/backend/Dockerfile`
  creates them with `--system`). Confirm for a given image with
  `docker run --rm --entrypoint id ghcr.io/sophieships/fermplot-backend:latest`.
- `70:70` is `postgres` in `postgres:16-alpine`. That image's entrypoint starts as
  root and chowns `PGDATA` itself, so this line is belt and braces; the backend's
  two are not — get them wrong and the first upload fails with `EACCES`.
- `corpus` is the odd one out: it is bind-mounted **read-only** at `/corpus`, so
  the container's user does not matter, but `ubuntu` has to own it because the
  demo-corpus step `rsync`s into it over `ssh`. It is optional — compose creates
  it root-owned on first `up` if it is missing, and the stack starts fine either
  way — but then section (o)'s copy fails until it is chowned. See (o).

---

## (c) Publishing images (on the Mac)

```bash
cd ~/repos/fermplot-redesign
git checkout main && git pull
cp .env.publish.example .env.publish   # once; then set the production values
make publish-images
```

`make publish-images` refuses a dirty tree, a non-`main` branch, a local `main`
behind `origin/main`, a missing or CRLF `.env.publish`, and a `.env.publish`
missing any `NEXT_PUBLIC_*` name (`FORCE=1` overrides the tree checks and then
deliberately does **not** move `:latest`). It builds `linux/arm64,linux/amd64`
through the dedicated buildx builder `fermplot-multiarch`, pushes
`sha-<short>`, and moves `:latest` only after both images are pushed.

One-time push credential, Sophie's login:

```bash
gh auth refresh -s write:packages,read:packages
gh auth token | docker login ghcr.io -u sophieships --password-stdin
```

Verify a publish is multi-arch:

```bash
docker manifest inspect ghcr.io/sophieships/fermplot-backend:latest | grep architecture
docker manifest inspect ghcr.io/sophieships/fermplot-frontend:latest | grep architecture
```

### Two-node builder: amd64 on the runner host

`fermplot-multiarch` has two nodes. The Mac node builds `linux/arm64` natively;
`the runner host` (x86_64, reached over Tailscale SSH) builds `linux/amd64`
natively. Before the second node existed, the amd64 leg ran under QEMU on the
Mac: 72 minutes for one `next build` on 2026-08-26, long enough for the buildx
client session to expire, after which the push loops on
`no active session … context deadline exceeded` and never finishes. With both
legs native a frontend publish is minutes, not an hour.

One-time setup, on the Mac (the builder is created by `make publish-images` if
missing; these two commands add and pin the nodes):

```bash
docker buildx create --append --name fermplot-multiarch \
  --platform linux/amd64 ssh://sophie@<host>
# Pin the Mac node to arm64. Without this buildx still hands amd64 to the Mac's
# emulated leg, because that node advertises linux/amd64 too.
docker buildx create --name fermplot-multiarch --node fermplot-multiarch0 \
  --platform linux/arm64 desktop-linux
docker buildx inspect --bootstrap fermplot-multiarch   # both nodes "running"
```

The box needs no GHCR login: registry credentials travel from the Mac's docker
config through the build session. It does need the daemon reachable as
`docker -H ssh://sophie@<host> info`, which is the first thing to check
when the node shows `inactive`. Prove routing with a throwaway build — the
amd64 line must print the box's CPU, not `VirtualApple`:

```bash
printf 'FROM alpine:3.20\nRUN grep -m1 "model name" /proc/cpuinfo || uname -m\n' > /tmp/Dockerfile.route
docker buildx build --builder fermplot-multiarch --platform linux/amd64,linux/arm64 \
  --no-cache --progress=plain /tmp
```

If the push ever stalls on `no active session` anyway, kill the client and
re-run `make publish-images`: the built layers are still in the builder's
cache, so the re-run hits `CACHED` on both `next build` legs and only pushes.

Docker Desktop hands the Mac node as many CPUs as its VM has — check
Settings → Resources; a 2-CPU VM is what made even the native arm64 leg take
~10 minutes.

`NEXT_PUBLIC_*` values are compiled into the frontend bundle here. Nothing in
`.env.prod` on the box can change them; changing one means a new publish.

---

## (d) First deploy

### 1. GHCR login on the box

The box pulls with a read-only classic PAT (`read:packages`, no expiry) that
lives only on the Mac. Piped over SSH so it never lands in a shell history, a
file on the box, or this repository:

```bash
ssh fermPlot_11.29.23 'docker login ghcr.io -u sophieships --password-stdin' \
  < ~/Documents/Credentials/fermplot-ghcr-pat.txt
```

### 2. Sync the deploy directory

From the repo root on the Mac. These are the only files the box needs — no
source tree, no Dockerfiles:

```bash
cd ~/repos/fermplot-redesign
rsync -av --relative \
  ./docker-compose.base.yml \
  ./docker-compose.prod.yml \
  ./docker/nginx/nginx.conf.template \
  ./docker/nginx/entrypoint.sh \
  ./scripts/ops/pg-backup-to-s3.sh \
  fermPlot_11.29.23:/srv/fermplot/deploy/
```

`--relative` is what preserves `docker/nginx/...` and `scripts/ops/...` under the
destination; the compose file bind-mounts those two nginx files by relative path,
so a flattened copy starts an nginx container with no config.

Re-run this after every merge that changes a compose file or the nginx template.

### 3. `.env.prod`

Created on the box, once, mode 600. It is never committed and never leaves the box.

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
# .env.prod.example is not synced; paste it, or scp it once and edit in place.
umask 077
openssl rand -base64 48   # -> JWT_SECRET
openssl rand -base64 48   # -> POSTGRES_PASSWORD (and the app-role password)
nano .env.prod
chmod 600 .env.prod
```

What the file must say, beyond the example's defaults:

```ini
FERMPLOT_DATA_ROOT=/srv/fermplot
ENV=production
AUTH_MODE=jwt
JWT_SECRET=<openssl rand -base64 48>
ALLOWED_ORIGINS=https://beta.fermplot.com
WORKSPACE_ENFORCEMENT_ENABLED=true
IMAGE_TAG=

POSTGRES_DB=fermplot
POSTGRES_USER=fermplot
POSTGRES_PASSWORD=<owner password>

DATABASE_URL=postgresql+psycopg://fermplot_app:<app password>@db:5432/fermplot
MIGRATION_DATABASE_URL=postgresql+psycopg://fermplot:<owner password>@db:5432/fermplot

UPLOAD_STORAGE_DIR=/app/storage/uploads
```

Five of those are easy to get wrong, and each fails in a way that does not name
itself:

- **`ALLOWED_ORIGINS` must contain `https://beta.fermplot.com`.** It is not only
  the CORS list: `require_trusted_origin` (`backend/app/core/origins.py:86`) uses
  it as the CSRF trusted set for `/api/auth/login`, `logout` and `refresh`. The
  example ships `https://fermplot.com`, which is a different origin, and sign-in
  then fails with `403 untrusted_origin` while everything else looks healthy.
- **`JWT_SECRET` must be at least 32 characters** (`backend/app/core/tokens.py:26`)
  and it signs sessions: changing it signs everyone out.
- **`POSTGRES_PASSWORD` and `MIGRATION_DATABASE_URL` must carry the same
  password.** `POSTGRES_PASSWORD` is what initdb gives the owner role `fermplot`
  on the very first start; `MIGRATION_DATABASE_URL` is how the backend connects
  as that role to migrate. Disagree and the entrypoint fails at `alembic upgrade`.
- **Both DSNs are required, and `DATABASE_URL` names a role nothing in production
  creates on its own.** `MIGRATION_DATABASE_URL` is the owner role `fermplot`,
  which is how migrations run; `DATABASE_URL` is `fermplot_app` with its own
  separately generated password, which is what the app runs as. `fermplot_app`
  is created by `docker/db/init-app-role.sql` — from Postgres's initdb hook, and
  **only `docker-compose.dev.yml` mounts it there**, so on this box the role does
  not exist until something makes it. That something is the entrypoint's
  `python -m app.db.app_role` (`backend/docker-entrypoint.sh:87-90`), which
  `docker-compose.prod.yml` turns on by defaulting `REPAIR_APP_DB_ROLE` to `1`.
  It runs after migrations, is idempotent, and sets the role's password to
  **exactly what `DATABASE_URL` carries** before re-granting the least-privilege
  runtime set (`backend/app/db/app_role.py`) — so the password in that DSN is the
  source of truth, not something to look up. It also needs *both* DSNs present:
  the entrypoint skips the repair silently if either is missing, and the first
  `up -d` then dies in `app.db.workspace_readiness` with a password-authentication
  failure for a role that was never created. Do not reuse the owner's password
  here.
- Percent-encode any `/`, `+`, `@`, `:` or `#` in a password before pasting it
  into a DSN, or generate DSN-safe passwords instead:
  `openssl rand -hex 32`.

### 4. Pull and start

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

`--env-file .env.prod` is not optional: `env_file:` populates containers but is
never read for `${...}` interpolation, so without the flag `IMAGE_TAG`,
`DATABASE_URL` and the `POSTGRES_*` values interpolate from `.env` or from
nothing. Do not *export* `IMAGE_TAG` in that shell either — an exported value
outranks `--env-file`, which silently defeats a pinned rollback.

The whole invocation is long enough to be worth an alias on the box:

```bash
echo "alias fp='docker compose --env-file /srv/fermplot/deploy/.env.prod -f /srv/fermplot/deploy/docker-compose.base.yml -f /srv/fermplot/deploy/docker-compose.prod.yml'" >> ~/.bashrc
```

### 5. Health checks

```bash
# On the box. Four containers, all Up; backend and frontend also "(healthy)".
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml ps

# Frontend through the compose nginx.
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/            # 200

# Backend through the compose nginx. 401 is the pass: it proves nginx reached
# the backend and the backend is enforcing. 502 means the backend is down.
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/api/auth/me  # 401

# The backend's own /health checks the database, and is NOT reachable through
# nginx: it is mounted at the app root, while nginx routes only /api/ to the
# backend, and the backend has no /api/health. Ask the container.
docker exec fermplot-backend python -c \
  "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=5).read())"
# b'{"status":"healthy","database":"connected"}'

docker inspect --format '{{.Name}} {{.State.Health.Status}}' fermplot-backend fermplot-frontend
```

After (f) puts the vhost and DNS in place, from anywhere:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://beta.fermplot.com/           # 200
curl -sS -o /dev/null -w '%{http_code}\n' https://beta.fermplot.com/api/auth/me # 401
curl -sSI https://beta.fermplot.com/ | grep -i '^cf-\|^server'                 # served by Cloudflare
```

Prove the real client IP survives both proxy hops — the rate limiter buckets on
it, and if it is wrong the whole internet shares one bucket:

```bash
curl -sS -X POST https://beta.fermplot.com/api/auth/login \
  -H 'Content-Type: application/json' -H 'Origin: https://beta.fermplot.com' \
  -d '{"email":"nobody@example.com","password":"wrong"}'          # 401
docker logs --tail 20 fermplot-backend | grep 'Sign-in refused'
# The address logged must be your public IP, not 127.0.0.1 or a 172.x docker address.
```

---

## (e) First administrator, then the demo corpus

Sophie runs this herself and types the password; nothing is emailed. (Once the
stack is up, `/forgot-password` is the self-service reset, and an admin can
still set a password through `PATCH /api/users/{id}`.) `-t` is required: the
command prompts.

```bash
ssh -t fermPlot_11.29.23 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec backend python -m app.db.bootstrap_admin'
```

It prompts for the address, then the password twice, and creates the account, the
`default` workspace, the platform `admin` grant, and an admin membership. Flags,
all optional: `--email` (also read from `BOOTSTRAP_ADMIN_EMAIL`),
`--display-name`, `--workspace-slug`, `--workspace-name`, `--force-add`. The
password can come from `BOOTSTRAP_ADMIN_PASSWORD` instead of the prompt, which is
how a non-TTY run works; prefer the prompt. Use the durable, project-owned
administrator address (`sophie@fermplot.com` for this deployment), not a legacy
personal address: access-request notifications are useful only when the person
reading them can sign in to the review page.

It is idempotent and it never rewrites an existing account's password. It refuses
outright if the database already holds accounts and the address given is not
already a platform administrator — `--force-add` is the deliberate override, and
exists because a colliding address would otherwise silently promote an ordinary
user.

**Demo corpus.** Production seeds nothing: `docker-entrypoint.sh` runs the
development personas and `DEV_DATA_PROFILE` only when `ENV=development`, and
refuses `DEV_DATA_PROFILE` outright otherwise. A demo box therefore needs a
curated workspace created after bootstrap, from the synthetic QA corpus in
`backend/sample-data/v2/`. The seeder is
`python -m app.db.seed_demo_corpus` (wrapper: `scripts/seed-demo-corpus.sh`) —
**see the seeder's docstring for the exact invocation**, including which
workspace it creates and which files it uploads. The corpus is entirely
synthetic; no customer data goes on this box.

That is the `--profile qa` default: ten runs, a few MB. The 1,000-run
company-history corpus is a separate, much larger step, and it needs the metric
catalog of section (n) first: it is section (o), at the end of this runbook.

---

## (f) TLS, vhost, DNS

Order: certificate on the box, then vhost, then DNS, then flip the zone to Full
(strict). Doing DNS first serves a Cloudflare 5xx while the origin has no cert.

### Origin CA certificate

Cloudflare Origin CA issues a 15-year certificate that only Cloudflare trusts —
which is all a Full (strict) origin needs, and there is nothing to renew. Not
certbot: the legacy vhosts use certbot and keep doing so, but this one does not.

Generate the key and CSR on the box so the private key never travels:

```bash
ssh fermPlot_11.29.23
sudo mkdir -p /etc/ssl/cloudflare && sudo chmod 700 /etc/ssl/cloudflare
sudo openssl req -new -newkey rsa:2048 -nodes \
  -keyout /etc/ssl/cloudflare/fermplot.key \
  -out /tmp/fermplot.csr \
  -subj "/CN=beta.fermplot.com"
sudo chmod 600 /etc/ssl/cloudflare/fermplot.key
cat /tmp/fermplot.csr
```

**API route.** The Origin CA endpoint authenticates with the account's *Origin CA
Key* (Cloudflare dashboard -> SSL/TLS -> Origin Server -> "Origin CA Key"),
passed as `X-Auth-User-Service-Key` — not a normal API token, and not the global
API key:

```bash
# on the box; needs jq
CSR="$(sudo cat /tmp/fermplot.csr)"
jq -n --arg csr "$CSR" '{
  hostnames: ["beta.fermplot.com", "*.fermplot.com"],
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

`requested_validity: 5475` is 15 years. Check `.success` in the response before
trusting the certificate; on failure `.errors` says why.

**Dashboard route**, equivalent and needs no key: fermplot.com -> SSL/TLS ->
Origin Server -> Create Certificate -> "Use my private key and CSR" (paste the
CSR above), RSA, hostnames `beta.fermplot.com` and `*.fermplot.com`, 15 years ->
copy the PEM into `/etc/ssl/cloudflare/fermplot.pem`. Letting Cloudflare generate
the key instead is also possible, but then the private key is displayed in a
browser and must be pasted onto the box; prefer the CSR.

Verify:

```bash
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -subject -dates
sudo openssl x509 -in /etc/ssl/cloudflare/fermplot.pem -noout -modulus | md5sum
sudo openssl rsa  -in /etc/ssl/cloudflare/fermplot.key -noout -modulus | md5sum   # must match
```

### Host vhost

`docker/nginx/app-vhost.example.conf` is the server block, and its header comment
carries the install detail. It terminates TLS with the pair above, restores the
visitor address from `CF-Connecting-IP` for Cloudflare's published ranges,
allows a 100M body and a 300s read timeout, and deliberately does not cache
`/api/`.

```bash
scp docker/nginx/app-vhost.example.conf fermPlot_11.29.23:/tmp/
ssh fermPlot_11.29.23 '
  sudo install -m 644 /tmp/app-vhost.example.conf /etc/nginx/sites-available/beta.fermplot.com &&
  sudo ln -sfn /etc/nginx/sites-available/beta.fermplot.com /etc/nginx/sites-enabled/beta.fermplot.com &&
  sudo nginx -t && sudo systemctl reload nginx'
```

`nginx -t` before reload, every time. A reload with a broken config leaves the
old workers up and the legacy certs unrenewed while you think you shipped.

### DNS and zone mode

Cloudflare zone `fermplot.com`: A record `beta` -> `<origin-ip>`, **Proxied**.
Then SSL/TLS -> Overview -> **Full (strict)**. Full (strict) is what makes the
origin certificate load-bearing; "Flexible" would send plaintext to the box and
"Full" would accept any certificate at all.

```bash
dig +short beta.fermplot.com          # Cloudflare anycast addresses, not <origin-ip>
curl -sSI https://beta.fermplot.com/  # 200, server: cloudflare
```

`dig` returning the Elastic IP means the record is grey-clouded — fix that before
going further, because the origin certificate is not publicly trusted and a
browser reaching the box directly gets a certificate error.

---

## (g) Routine deploy

Four commands, in this order, after a merge to `main`:

```bash
# Mac
cd ~/repos/fermplot-redesign && git checkout main && git pull && make publish-images

# box
ssh fermPlot_11.29.23 'cd /srv/fermplot/deploy \
  && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull \
  && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d'
```

Then the health checks in (d)(5). Re-run the rsync in (d)(2) as well if the merge
touched `docker-compose.*.yml` or `docker/nginx/*`.

### Planner cost

`docker-compose.base.yml` starts PostgreSQL with `-c random_page_cost=1.1`: the
default of 4 assumes spinning disks, and on this box it priced the `measurements`
indexes above a full scan (#594). Verify it on any deploy that recreates the
database container:

```bash
docker exec fermplot-db psql -U fermplot -d fermplot -Atc \
  "select setting, source from pg_settings where name = 'random_page_cost'"
# 1.1|command line
```

A `command:` change reaches a running container only when the container is
recreated; `up -d` does that when the service definition changed. It is a restart
of the database — a few seconds of `/health` 503 from the backend, no data loss (the
data directory is the EBS bind mount). To back the setting out, remove the
`command:` line and `up -d db` again.

**Done once, 2026-08-27 rollout.** The 2026-08-26 mitigation was
`ALTER SYSTEM SET random_page_cost = 1.1`, which lives in `postgresql.auto.conf` inside
the data directory. A command-line option outranks it, so it was inert once the
container was recreated — but it is hidden state that would survive removing the
`command:` line, so it was cleared:

```bash
docker exec fermplot-db psql -U fermplot -d fermplot -c "ALTER SYSTEM RESET random_page_cost"
docker exec fermplot-db psql -U fermplot -d fermplot -c "SELECT pg_reload_conf()"
```

`ALTER SYSTEM` must be its own `psql -c`: a multi-statement `-c` runs in one
transaction and `ALTER SYSTEM` refuses to run inside one.

---

### Adopting an index-only baseline bump in place (done once, 2026-08-27)

The pre-user policy is "bump the revision, rebuild the database". Beta is not
disposable any more in practice — it holds real accounts and access requests and a
6 M-row corpus that takes hours to reload — so a revision whose *only* schema change
is an index swap was adopted in place instead of by rebuild, and this is the recipe
if that ever has to happen again. It is safe only when the new revision's DDL differs
from the running database by indexes alone; anything else is a rebuild.

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
P="docker exec fermplot-db psql -U fermplot -d fermplot"
# 1. Build the new index without blocking writes, using the exact definition the
#    model declares (backend/app/models/domain.py, Measurement.__table_args__).
$P -c "CREATE INDEX CONCURRENTLY idx_measurements_run_quality ON measurements (run_id, quality) INCLUDE (workspace_id)"
# 2. Drop the one it replaces.
$P -c "DROP INDEX CONCURRENTLY idx_measurements_run_quality_time"
# 3. Stamp the revision the code now expects, so the entrypoint's `alembic upgrade
#    head` is a no-op instead of a refused downgrade.
$P -c "UPDATE alembic_version SET version_num = 'pre_user_20260827_01'"
# 4. Deploy as usual (section (g)); then prove the index set matches a fresh build:
$P -Atc "select indexdef from pg_indexes where tablename = 'measurements' order by 1"
```

Compare the last listing with `make dev-db-rebuild` + the same query on the Mac; any
difference means the box is not on the baseline it claims and must be rebuilt.

---

## (h) Rollback

`:latest` moved, so re-pulling does not go back. Pin the tag instead:

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml images  # what is running now
sed -i 's/^IMAGE_TAG=.*/IMAGE_TAG=sha-<short>/' .env.prod
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

`sha-<short>` is the short commit the image was published from; every publish
pushes one. `gh api /orgs/.../packages` is not needed —
`docker buildx imagetools inspect ghcr.io/sophieships/fermplot-backend:sha-<short>`
confirms a tag exists before you pin it.

Set `IMAGE_TAG=` (empty) again to return to `:latest`.

**Rolling code back does not roll the schema back.** The baseline refuses
downgrades by design, so a rollback across a revision bump means restoring the
database from (i) as well. Check `docker logs fermplot-backend | grep -i alembic`
on the deploy you are backing out of before assuming a code-only rollback is
enough.

---

## (i) Backups and restore

**Backups run on the box.** `scripts/ops/pg-backup-to-s3.sh` pipes
`pg_dump | gzip | aws s3 cp -` to
`s3://fermplot-backups-695259538164/beta/<UTC date>.sql.gz`, logging to
`/var/log/fermplot-backup.log`. It needs no AWS keys: the instance profile
`fermplot-beta-backup` carries `s3:PutObject` and `s3:ListBucket` on that bucket
and nothing else. Versioning keeps an overwritten object for 7 days; the
lifecycle rule expires current objects at 35.

Install (the script is synced to the box by (d)(2)):

```bash
ssh fermPlot_11.29.23
sudo touch /var/log/fermplot-backup.log && sudo chmod 640 /var/log/fermplot-backup.log
sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh     # run once by hand first
sudo tail -20 /var/log/fermplot-backup.log
```

Then add exactly this line to **root's** crontab (`sudo crontab -e`):

```cron
17 9 * * * /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh
```

09:17 UTC — off the hour, because every cron on every box fires at `:00`, and in
the small hours of US Pacific when this deployment is idle. Root, because
`/var/log/fermplot-backup.log` and the docker socket both want it, and cron mails
root on any non-zero exit. The script sets its own `PATH`; cron's does not
include `docker` or `aws`.

Confirm the schedule and that objects are landing:

```bash
sudo crontab -l | grep pg-backup
aws s3 ls s3://fermplot-backups-695259538164/beta/ --human-readable | tail -7
```

**Restore rehearsal runs on the Mac**, not on the box. The instance profile is
write-only on purpose — a `aws s3 cp` *down* returns `AccessDenied` there, and
granting the role `s3:GetObject` to make it runnable on the box would give away
the property that a compromised box cannot read its own backup history. The Mac's
`aws` is authenticated as `arn:aws:iam::695259538164:user/<user>` and has what it
needs.

```bash
cd ~/repos/fermplot-redesign
./scripts/ops/pg-restore-rehearsal.sh
```

It downloads the newest `beta/*.sql.gz`, checks the gzip stream, starts a
throwaway `postgres:16-alpine`, creates the `fermplot` and `fermplot_app` roles
the dump's `OWNER`/`GRANT` statements name (a plain `pg_dump` carries no
`CREATE ROLE`), restores with `ON_ERROR_STOP=1`, prints row counts for `users`,
`workspaces` and `runs`, and removes the container on the way out — success or
failure. Non-zero exit means the backup is not a backup.

Do this at least quarterly, and before any migration that is not trivially
reversible.

**Restoring for real** is the same shape pointed at the live stack, and is a
deliberate, destructive act:

```bash
# on the box, with the stack stopped except the database
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml stop backend frontend nginx
# copy the chosen dump up from the Mac (the box cannot fetch it):
#   scp <dump>.sql.gz fermPlot_11.29.23:/tmp/
gzip -dc /tmp/<dump>.sql.gz | docker compose --env-file .env.prod \
  -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d postgres -v ON_ERROR_STOP=1
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

Restore into a freshly created database rather than over a populated one, and
rehearse the exact command in the throwaway container first.

**Uploads are not in these backups.** `/srv/fermplot/uploads` holds the source
files behind every ingested run and is protected only by living on the EBS volume.
An EBS snapshot of `vol-0160b910217317e1a` covers it; take one before anything
that touches the volume.

---

## (j) Audit partition maintenance

`audit_logs` is partitioned monthly. A missing partition is not an outage — rows
land in `audit_logs_default` and the table degrades quietly — which is exactly why
it belongs on a schedule rather than in an alert.

**Before 1 September 2026**, run the `audit_logs_2026_09` DDL from
`docs/ops/audit-partitions.md`, then verify:

```bash
ssh fermPlot_11.29.23
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d fermplot -v ON_ERROR_STOP=1 -c "
CREATE TABLE IF NOT EXISTS public.audit_logs_2026_09
    PARTITION OF public.audit_logs
    FOR VALUES FROM ('2026-09-01 00:00:00+00') TO ('2026-10-01 00:00:00+00');"

# Coverage, and that nothing recent fell into the default partition.
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d fermplot -c "
SELECT child.relname, pg_get_expr(child.relpartbound, child.oid)
FROM pg_inherits
JOIN pg_class parent ON pg_inherits.inhparent = parent.oid
JOIN pg_class child  ON pg_inherits.inhrelid  = child.oid
WHERE parent.relname = 'audit_logs' ORDER BY 1;"

docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(*) AS rows_in_default FROM public.audit_logs_default;"
```

Create the next month's partition every month, one per month, ahead of time.

---

## (k) Cost and footprint checklist

Run this when anything feels expensive, and after every deploy that changed
compose. What should be true:

```bash
ssh fermPlot_11.29.23 'docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"'
```

**Exactly four containers, no more:**

| Container | Image |
| --- | --- |
| `fermplot-backend` | `ghcr.io/sophieships/fermplot-backend` |
| `fermplot-frontend` | `ghcr.io/sophieships/fermplot-frontend` |
| `fermplot-nginx` | `nginx:alpine` |
| `fermplot-db` | `postgres:16-alpine` |

Anything else — a leftover legacy Dash container, a second stack from a stray
`up` in the wrong directory, a `postgres` someone started to poke at — is either
a bug or a cost, and usually both.

- **Host nginx runs, from systemd.** Nothing else listens publicly:
  `sudo ss -tlnp | grep -v 127.0.0.1` should show only `:22`, `:80`, `:443`.
  Port 8080 must be bound to `127.0.0.1` only.
- **Instance type is `t4g.medium`.** Not larger. `production.tfvars` in the
  infrastructure repo says `t4g.large` and is wrong about this box.
- **The Elastic IP is attached.** AWS bills an *unattached* Elastic IP by the
  hour, so a detached one is pure waste, and it is exactly what a stop/start
  without an EIP leaves behind. `aws ec2 describe-addresses` on the Mac:
  `<origin-ip>` must show an `InstanceId`.
- **GitHub Actions never builds an image.** `gh run list --workflow docker-build.yml`
  should show nothing triggered by a merge; that workflow keeps only
  `workflow_dispatch` and `v*` tags. Images come from `make publish-images`. This
  is a deliberate defence of the fleet's 2,000-minute cap.
- **Two EBS volumes, 20 GB each** (root + `vol-0160b910217317e1a`), one S3 bucket
  under a 35-day lifecycle. `df -h /srv/fermplot` and
  `aws s3 ls s3://fermplot-backups-695259538164/beta/ --summarize --human-readable`
  are the two numbers worth watching. The company-history corpus (o) is the one
  thing that can fill the data volume on its own: ~11 MB of database per run, so
  the full 1,000 is ~10-11 GB of a 20 GB volume, and the nightly dump of it lands
  in S3 too. Load a subset with `--limit`, or grow the volume, before loading it.
- **Prune after a few deploys.** Superseded image layers accumulate on a 20 GB
  root volume: `docker image prune -f` (never `-a` while a rollback tag matters,
  and never `docker system prune --volumes`).

---

## (l) `app.fermplot.com` cutover

Residual, at leisure, and gated on Sophie's go-live nod.

**No data migrates.** The legacy Dash app has its own store; the redesign has its
own Postgres and its own corpus. There is nothing to move, nothing to reconcile,
and no parallel run to soak — the legacy app carried no users, which is why the
cutover was a full one.

The legacy container was stopped in 4.0. What remains:

1. Point `app.fermplot.com` at this stack, either by giving it the same
   `proxy_pass http://127.0.0.1:8080` treatment in its own server block, or by
   parking it on `return 301 https://beta.fermplot.com$request_uri`.
2. Its certificate is certbot-managed today. If it keeps terminating TLS on the
   host, leave certbot to it; if it becomes a Cloudflare-proxied redirect, the
   Origin CA certificate already covers `*.fermplot.com`.
3. Decide `app.<legacy>.com` at the same time — same legacy vhost shape, and it
   should not outlive the rename.
4. Retire the legacy operational surfaces afterwards: `fermPlot_server/`, and the
   production regions of `fermPlot-infrastructure/ansible/playbook.yml`, which
   target only `test.*` hosts and were never rewritten for this box. That is a
   filed follow-up, not part of the cutover.

Do not edit the legacy vhosts before that nod. They are the only thing holding
port 443 while `beta` is being proven.

---

## (m) Access requests and invites

The public sign-up form (`/request-access` → `POST /api/auth/request-access`)
writes an `access_requests` row and emails `ACCESS_REQUEST_NOTIFY_TO`
(`sophie@fermplot.com`). Approval happens signed in, on
`/admin/access-requests` (`POST /api/access-requests/{id}/approve`), never from
a link in the mail: a link that approves on GET is one prefetcher or one
forwarded message away from approving by accident. Approval creates the
account, a workspace it administers, optional Demo Lab access and optional
platform admin, then emails the requester a single-use invite link
(`/invite/accept?token=…`) that sets their password and signs them in.

**Mail goes through Amazon SES with the instance profile's credentials** —
`EMAIL_BACKEND=ses` in `.env.prod`, no AWS keys on the box. The instance role
needs `ses:SendEmail` on the `fermplot.com` identity **and** on the
configuration set below, and the sender (`EMAIL_FROM`) must be on that
verified domain.

**Bounces and complaints are reported, not dropped.** Every send goes through
the SES configuration set `fermplot-beta` — the `fermplot.com` identity has it
as its default, and `EMAIL_SES_CONFIGURATION_SET=fermplot-beta` in `.env.prod`
names it explicitly so a future identity does not silently lose it. Its event
destination publishes `BOUNCE`, `COMPLAINT`, `REJECT`, `RENDERING_FAILURE` and
`DELIVERY_DELAY` events to the SNS topic
`arn:aws:sns:us-east-1:695259538164:fermplot-ses-events`, which mails
`sophie@fermplot.com` (an email subscription; it is live only once the
"AWS Notification - Subscription Confirmation" mail has been confirmed).
A hard bounce on an invite therefore reaches the administrator even though
the API answered 202 and the log line is on the box. This is also what
AWS reviews first when deciding production access: a sender with no
bounce handling is refused. Verify the wiring from the Mac:

```bash
aws sesv2 get-configuration-set-event-destinations --configuration-set-name fermplot-beta \
  --query 'EventDestinations[].{name:Name,enabled:Enabled,types:MatchingEventTypes}'
aws sns list-subscriptions-by-topic --topic-arn arn:aws:sns:us-east-1:695259538164:fermplot-ses-events \
  --query 'Subscriptions[].{endpoint:Endpoint,arn:SubscriptionArn}'   # "PendingConfirmation" until confirmed
aws iam get-role-policy --role-name fermplot-beta-backup --policy-name fermplot-ses-send \
  --query PolicyDocument.Statement[0].Resource        # both ARNs: the identity and the configuration set
```

The role policy must list the configuration-set ARN: SES authorises
`SendEmail` against every resource the call names, and a send that is
routed through a set the role may not use is refused with
`AccessDeniedException`, which the mail module logs and swallows like any
other delivery failure. SES sandbox-to-verified-recipient sends go through
the set too, so the bounce topic can be exercised with
`bounce@simulator.amazonses.com` as an approved request's address.

**While the SES account is in the sandbox, only recipients on a verified
identity receive mail.** `fermplot.com` is verified, so the notification to
`sophie@fermplot.com` is delivered; an invite to a requester on any other domain
is accepted by SES and then dropped. That is why the approve response always
carries `invite_url` and `invite_expires_at`, and why the review page shows the
link after approving: forward it by hand until production access is granted.
`aws sesv2 put-account-details --production-access-enabled` submits the request
and `aws sesv2 get-account --query Details.ReviewDetails.Status` reports it;
the first request (case 178746847800447, 2026-08-23) came back `DENIED`, so a
re-application has to describe the sending use case, the volume, and the
bounce/complaint handling above.

To re-send an invite — or to give any existing account a set-password link by
hand — call `POST /api/users/{user_id}/invite` as a platform admin. It returns
the link and emails it. People also reset their own password: `/forgot-password`
(`POST /api/auth/forgot-password`, always 202) mails a one-hour, single-use link
to `/reset-password?token=…`, which sets the password and signs them in. Both
links are bound to the password hash at issue time, so issuing a new one does
not retire an older unused one; setting the password does. In the SES sandbox
the reset mail, like the invite, only reaches `@fermplot.com` addresses.

An invite's printed expiry is not a promise that its account still exists. A
pre-user database rebuild discards the user ID named by every outstanding invite
and password-reset token, so those links stop working immediately. After a
rebuild, bootstrap the durable platform administrator first, then ask any tester
whose account was discarded to request access again and approve the new request.
For an account that still exists, `/forgot-password` is the recovery path for an
expired, used, or superseded invite.

Nothing here changes the rollback or backup story. The `access_requests` table
arrived with a baseline bump (`pre_user_20260823_01`), so the first deploy that
carries it is not a plain `pull && up -d`: a database stamped with the previous
revision id fails `alembic upgrade head` (the old id no longer exists). Take a
backup (i), stop the stack, move `/srv/fermplot/pgdata` aside, `up -d` to build
the new baseline, then re-run (e) — bootstrap admin and demo corpus — since the
data is reproducible by construction while the pre-user policy holds.

---

## (n) Metric catalog

The bioprocess metric catalog (`measurement_types`) is **global reference data**,
identical in every environment. Ingestion resolves every CSV column against it,
so an empty catalog is not a degraded mode: `MetricResolver` matches nothing,
normalize skips every parsed row, curate writes nothing, and `POST /api/runs/compare`
returns `series: []`. Until 2026-08-23 the entrypoint seeded it only when
`ENV=development`, so production booted with zero rows and every upload reported
success while producing no measurements.

The container now seeds it on every start, through `MIGRATION_DATABASE_URL` when
one is configured, before the readiness probe — and `app.db.workspace_readiness`
refuses to boot on an empty catalog and prints the row count. Nothing below is
needed on a box deployed after that change; it is the recovery path for one that
was not.

Every command runs from the deploy directory on the box. Set once per shell:

```bash
ssh fermPlot_11.29.23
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

Idempotent upsert; safe to re-run. `fermplot_app` does hold write privileges on
`measurement_types` once `REPAIR_APP_DB_ROLE=1` has run, but seed through the
owner DSN so the command does not depend on that repair having happened:

```bash
dcp exec -T -e DATABASE_URL="$MIGRATION_DATABASE_URL" backend \
  python -m app.db.seeds.runner metrics
```

Without an owner DSN in the environment, the plain form uses the runtime DSN:

```bash
dcp exec -T backend python -m app.db.seeds.runner metrics
```

Re-verify with the count from step 1 before going on.

### 3. Re-ingest the uploads that produced nothing

The uploaded CSVs are still on the `uploads` volume, so the data is recovered by
re-running the pipeline — no database rebuild. Preview first:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace demo-lab --dry-run
```

It lists every data source in that workspace with no `measurements_normalized`
rows. Drop `--dry-run` to write:

```bash
dcp exec -T backend python -m app.db.reprocess_uploads --workspace demo-lab
```

Each data source is committed on its own and each line reports the curated row
count, so one unreadable source file does not discard the rest. The sweep is
idempotent — a second run finds nothing — and it refuses to run at all while the
catalog is still empty. Repeat for any other workspace (`--workspace default`).

Re-running the pipeline also refreshes `run_start_ts_utc` / `run_end_ts_utc`, so
the Start and End columns on the run list populate.

For a single data source with an operator already signed in, the HTTP route does
the same thing:

```
POST /api/ingestions/{data_source_id}/reprocess
  X-Api-Key: …            (or a session cookie)
  X-Workspace-ID: …       (workspace technician or above)
```

### 4. Confirm the recovery

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(*) AS curated FROM measurements;
   SELECT status, count(*) FROM ingestion_jobs GROUP BY status;
   SELECT count(*) FILTER (WHERE run_start_ts_utc IS NULL) AS runs_without_bounds FROM runs;
   SELECT status, count(*) FROM uploaded_files GROUP BY status;"
```

`measurements` must be non-zero, `ingestion_jobs` must hold no `failed` rows for
the recovered sources, and `runs_without_bounds` must be 0. Then open
`/analytics/compare`, pick two runs and Relative time: the chart draws. An
upload that genuinely maps no column now finishes `failed` with the reason on the
job, the upload row, and the Data Library, instead of reporting success.

---

## (o) The 1,000-run company-history corpus

Optional, and deliberately its own step: it is ~1,000 runs and ~6.2 M
measurements, which is two orders of magnitude more than `--profile qa` and
does not fit through the upload endpoint. It is generated on the Mac, copied to
the box, and loaded by a command inside the backend container reading the
read-only `/corpus` bind mount that `docker-compose.prod.yml` declares.

**Before you start — check all four:**

1. **Disk.** Measured locally: PostgreSQL grows by **~10-11 GB** for the full
   1,000 runs (measurements + its raw/normalized siblings and their indexes),
   plus ~70 MB for the corpus on the host and ~70 MB of retained upload copies
   under `/srv/fermplot/uploads`. The data volume is 20 GB. Check what is free,
   and either grow the EBS volume first or load a subset with `--limit`:

   ```bash
   ssh fermPlot_11.29.23 'df -h /srv/fermplot'
   ```

   As a rule of thumb the load costs **~11 MB of database per run**. 300 runs
   (~3.3 GB) is a comfortable demo on the volume as it stands today.
2. **The workspace exists and is active.** `app.db.ensure_demo_workspace` does
   that, and step (e) has already run it. The loader refuses an archived or
   quarantined workspace rather than writing runs nobody can see.
3. **The global metric catalog is seeded — section (n).** The loader resolves
   every corpus column to a metric before it writes anything, and refuses
   outright if the catalog is empty. A box deployed after 2026-08-23 seeds it at
   container start and will not boot without it, so this is normally already
   true; verify with section (n) step 1, and if the count is 0, do section (n)
   before coming back here. The loader's refusal names the seed command, so a
   miss costs one failed command rather than a half-loaded workspace.
4. **The corpus staging directory exists and `ubuntu` can write it.** Compose
   creates `/srv/fermplot/corpus` root-owned on first `up` if it is missing,
   which the `rsync` then cannot write into. Do it by hand once:

   ```bash
   ssh fermPlot_11.29.23 'sudo mkdir -p /srv/fermplot/corpus && sudo chown ubuntu:ubuntu /srv/fermplot/corpus && ls -ld /srv/fermplot/corpus'
   ```

   The container only ever reads it (`:ro`), so world-readable is enough on the
   container side. Two more things have to be in place before the mount and the
   command exist on the box: the updated `docker-compose.prod.yml` has to be
   synced and the backend container recreated (`up -d` — a running container
   never gains a volume), and the backend image has to be one published after
   this change, because `app.db.load_demo_corpus` is not in older ones. Both are
   an ordinary deploy: section (g).

**Then run it, from the Mac, as one command:**

```bash
cd ~/repos/fermplot-redesign/backend
uv run python -m app.db.seed_demo_corpus --profile company-full
```

It generates `backend/generated-data/company_history_1k/` if it is not already
there (~3 min, ~70 MB, git-ignored — it refuses to write anywhere git tracks),
`rsync`s it to `/srv/fermplot/corpus/company_history_1k/`, then starts the
container-side load **detached** under `setsid` and tails its log. Useful flags:
`--skip-workspace` (skip the `ssh` workspace step when it has already run),
`--corpus-host-dir`, `--actor`, `--load-timeout-hours`.

**Expected duration.** The load walks every run through the full ingestion
pipeline one at a time. Measured on an M-series Mac against local PostgreSQL:
**~10.9 s per run**, i.e. **~3 h for 1,000 runs**, after ~2 min of up-front
manifest and checksum validation over the whole corpus. The rate is flat — it
does not degrade as the database grows — so `--limit N` costs about `N × 11 s`.
A `t4g.medium` is slower; budget **5-9 h** and expect to leave it running.
Nothing is lost if you walk away: the load is detached and survives the `ssh`
session ending, and `--load-timeout-hours` (default 12) only bounds how long the
Mac follows the log.

**Watching and resuming.** The container writes to
`/srv/fermplot/corpus/load-company_history_1k.log` on the host, and its exit
status to `…log.status`:

```bash
ssh fermPlot_11.29.23 'tail -f /srv/fermplot/corpus/load-company_history_1k.log'
```

Re-running `--profile company-full` is always safe. If a load is still running
it follows that one instead of starting a rival; otherwise it resumes from the
`corpus_loads` ledger, skipping runs already loaded (after re-verifying their
checksums) and retrying the ones that failed. To run the loader directly in the
container instead — the same thing without the copy step:

```bash
ssh fermPlot_11.29.23 'cd /srv/fermplot/deploy && docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/company_history_1k/manifest.jsonl --workspace demo-lab --actor sophie'
```

Its flags: `--dry-run` (validate the manifest, every checksum, and the metric
catalog; write nothing), `--limit N` (load the first N runs and stop, still
resumable), `--progress-every N`, `--timezone`. Exit codes: `0` loaded, `1`
some runs failed and the ledger is resumable, `2` it could not start at all.

Everything loaded is synthetic. Program, site, scale, organism, and product
land in `run_metadata`, which is where `GET /api/runs` and `/api/runs/facets`
read the Runs table's Program / Site / Scale columns from.

### Repairing a corpus loaded before absolute timestamps

A corpus loaded before the loader anchored its runs (#533) has a correct run
start and nothing else absolute: `measurements.ts_utc` is NULL, the events sit
about eighteen months earlier at the loader's old fixed epoch, and the phases
have no timestamps at all — so Compare warns `missing_absolute_timestamps` on
every corpus series and anchoring to an event silently changes nothing.
Reloading would fix it and costs the 3-9 h above; the backfill derives every
value from each run's own start instead, in minutes. Preview first:

```bash
dcp exec -T backend python -m app.db.backfill_corpus_timestamps \
  --workspace demo-lab --dry-run
```

Drop `--dry-run` to write. Only runs the corpus loader created are touched, so
an operator's own uploads in the same workspace are left alone; each run is
committed on its own, so an interrupted sweep keeps what it finished and is
resumed by re-running it; and a second run reports no work. The sweep also gives
the `feed` phase extent on corpora generated with a zero-length one.

Confirm — all three counts must be 0:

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

A corpus loaded before the loader placed it on the calendar (#547) has a second
problem: every run starts at load time, so a generated company history reads as
one morning and its completed runs end weeks in the future. The run offsets
survive only in the manifest, so the repair reads it, recomputes the timeline
the loader would compute today — day zero is the load ledger's creation time
minus the corpus's `run_start_day` spread and its longest run — moves each run
onto its own start, and then sweeps as above so everything else restates from
there. Preview first:

```bash
dcp exec -T backend python -m app.db.backfill_corpus_timestamps \
  --workspace demo-lab --rebase-starts \
  --manifest /corpus/company_history_1k/manifest.jsonl --dry-run
```

Drop `--dry-run` to write. The manifest must be the one the workspace was
loaded from: the command refuses a corpus fingerprint the load ledger does not
carry, and refuses to run while the workspace holds a corpus run the manifest
does not describe — rebasing from another generation would move the runs to
plausible-looking wrong dates. A second run reports no work.

Confirm — the corpus should span months, and nothing may end after the load:

```bash
dcp exec -T db psql -U fermplot -d fermplot -c \
  "SELECT count(DISTINCT r.run_start_ts_utc::date) AS distinct_start_days,
          min(r.run_start_ts_utc), max(r.run_end_ts_utc),
          (SELECT max(created_at) FROM corpus_loads) AS load_anchor
     FROM runs r WHERE r.metadata->>'corpus_run_key' IS NOT NULL;"
```
