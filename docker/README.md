# FermPlot Docker Operations

Local Docker only. Deploying is `docs/ops/deploy-production.md`: the host, the images
it pulls, TLS, backups, rollback and the bootstrap-admin command are there and not
repeated here.

## Compose Modes

- **Base + Dev**: hot reload, source bind mounts, ports published on loopback.
- **Base + Prod**: the runner images, no bind mounts, nginx in front. The deploy host
  runs this overlay; running it locally checks the same configuration, it is not a
  deployment.

## Development Mode

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

# Frontend:    http://localhost:3100
# Backend API: http://localhost:8100
```

The development backend migrates the database and reconciles identities and the metric
catalog. If a metric lacks a canonical unit, the backend uses the unit from alpha's plans
(`DEV_CANONICAL_UNIT_PLANS`) when one exists. The backend defaults to
`DEV_DATA_PROFILE=demo`, including when the variable is empty. This profile loads the
eight-run Development Sandbox and the 12-run Fictional Company History preview.

Set `DEV_DATA_PROFILE=minimal` for the sandbox only, `scale` to generate and load the
1,000-run history, or `none` to load no corpus. The backend keeps existing matching loads
and skips loading them again. The stack needs no `.env` file. The `Clean clone` workflow
starts it from the tracked files alone.

### Database access (pgAdmin)

The dev `db` service publishes host port `5532` (the container still listens on
`5432`). Host `localhost`, port `5532`, user/password/database all `fermplot`. The
backend uses `db:5432` over the Compose network. If another process uses `5532`, change
the mapping in `docker-compose.dev.yml`.

### Status, logs, teardown

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml logs -f
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down          # add -v to drop volumes
```

### Complete rebuild

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down -v --remove-orphans
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml build --no-cache
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d
```

### Job worker

The `worker` service runs response jobs, artifact materializations and previews on threads
beside ingestion. The API, worker and operator containers must share the storage parent
containing uploads and the retained-file exclusion lock (`docs/ops/response-runtime.md`).

## Production-like Mode (locally)

```bash
cp .env.prod.example .env.prod

# The prod overlay bind-mounts three data paths under FERMPLOT_DATA_ROOT, which
# defaults to the deploy host's /srv/fermplot. Point it somewhere writable, or
# Docker Desktop refuses the mount: macOS does not share /srv.
echo 'FERMPLOT_DATA_ROOT=./.data' >> .env.prod

export IMAGE_TAG=prod-$(date +%s)
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml build --no-cache backend frontend
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d

# http://127.0.0.1:8080  (the nginx container publishes on loopback only)
```

This mode needs three things:

- `--build` forces a build of your working tree. The prod overlay names the
  published GHCR images. Without the flag, Compose reuses a local image with the tag or
  pulls the published image.
- `--env-file .env.prod` is what feeds the `${...}` values in the overlay.
  `env_file:` populates containers. Compose never uses it for interpolation. Without the
  flag, Compose interpolates from `.env`. This sets `DATABASE_URL` and
  `POSTGRES_*` to development values or empty strings. Either value overrides
  what `.env.prod` sets.
- Export one `IMAGE_TAG` for both commands. A command-prefix assignment would apply only to
  the first command. In that case, `up` would run `:latest` from the registry and skips the
  image you just built.

  Never export the tag on the deploy host. An exported value overrides `--env-file`.
  It would replace a pinned rollback tag (`docs/ops/deploy-production.md`).

### Preview the merged configuration

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml config
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml config
```

## Health Checks

```bash
docker inspect --format='{{json .State.Health}}' fermplot-backend
docker inspect --format='{{json .State.Health}}' fermplot-frontend

# The backend's /health is at the app root, not under /api/, so nginx does not
# route to it. Ask the container.
docker exec fermplot-backend python -c \
  "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=5).read())"
```

## Nginx

`docker/nginx/nginx.conf.template` configures the container. Nginx uses gzip for frontend
text types except `text/event-stream`, where compression would buffer SSE. It also skips gzip
for `/api/` because the filter would weaken the backend's ETags and break `If-Match`. It
limits request bodies to 51m. It sends `/` to the frontend and `/api/` to the backend.
The backend route has a 300s read timeout for the streaming export.

`docker/nginx/entrypoint.sh` copies the configuration into place and runs `nginx -t`
before starting Nginx. An invalid configuration stops startup and logs the parse error.
This check prevents repeated restarts.

The frontend image is a second nginx (`docker/frontend/nginx.conf`) that serves the
built app on port 3000 and sets the security headers; it does not proxy `/api/`.

`docker/nginx/app-vhost.example.conf` is not part of any compose stack: it is the
host nginx server block for the deploy host, installed per `docs/ops/deploy-production.md`.

Validate compression on a running prod-like stack:

```bash
curl -sI -H 'Accept-Encoding: gzip' http://127.0.0.1:8080/ | grep -i 'content-encoding\|vary'
```

## Troubleshooting

```bash
# Frontend waiting on backend
docker exec fermplot-frontend curl -sS http://backend:8000/health

# CORS or CSRF refusals - ALLOWED_ORIGINS is both the CORS list and the trusted
# origin set for the cookie auth routes
docker exec fermplot-backend printenv ALLOWED_ORIGINS

# Upload failures: the bind-mounted directory must be writable by the image's
# appuser, not root
docker exec fermplot-backend ls -ln /app/storage/uploads
docker exec fermplot-backend printenv UPLOAD_STORAGE_DIR
```
