# FermPlot Docker Operations

Local Docker only. Deploying is `docs/ops/deploy-production.md`: the host, the images
it pulls, TLS, backups, rollback and the bootstrap-admin command are there and not
repeated here.

## Compose Modes

- **Base + Dev**: hot reload, source bind mounts, ports published for development.
- **Base + Prod**: the runner images, no bind mounts, nginx in front. The deploy host
  runs this overlay; running it locally checks the same configuration, it is not a
  deployment.

## Development Mode

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

# Frontend:    http://localhost:3100
# Backend API: http://localhost:8100
```

The development backend migrates the database, reconciles identities and the
metric catalog, and defaults to `DEV_DATA_PROFILE=minimal`: the eight-run
Development Sandbox only. Set `DEV_DATA_PROFILE=demo` to add the 12-run Fictional
Company History preview, `scale` to generate/load the 1,000-run history, or `none`
to load no corpus. Existing matching loads are preserved and skipped.

### Database access (pgAdmin)

The dev `db` service publishes host port `5532` (the container still listens on
`5432`). Host `localhost`, port `5532`, user/password/database all `fermplot`. The
backend keeps talking to `db:5432` over the compose network. If `5532` is taken,
change the mapping in `docker-compose.dev.yml`.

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

### Response runtime

`response-runtime` (`python -m app.workers.response_runtime`) is Linux only: it proves child
process identity through pidfd and `/proc` and refuses to start elsewhere, which is why it is
a compose service and not a native process. The API, worker, response runtime and operator
containers must share the storage parent containing uploads and the retained-file exclusion
lock. `make ci-response-containment` runs its process containment suite in a
task-owned image built from the same Dockerfile, not in this compose project
(`docs/ops/response-runtime.md`).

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
  published GHCR images, so without it compose reuses whatever is tagged locally
  or pulls the published image.
- `--env-file .env.prod` is what feeds the `${...}` values in the overlay.
  `env_file:` populates containers and is never read for interpolation. Without
  the flag compose interpolates from `.env`, so `DATABASE_URL` and the
  `POSTGRES_*` values become the development ones or empty strings, and either
  way they override what `.env.prod` sets.
- One *exported* `IMAGE_TAG` for both commands: a command-prefix assignment would
  not survive to the second, and `up` would then run `:latest` from the registry
  instead of what was just built. On the deploy host never export it: an exported
  value overrides `--env-file` and would replace a pinned rollback tag
  (`docs/ops/deploy-production.md`).

A locally built frontend passes no `NEXT_PUBLIC_*` build args, so it compiles the
in-app defaults. Published images get those values from `.env.publish` through
`make publish-images` (`make help`, release targets).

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

`docker/nginx/nginx.conf.template` is the container's config: gzip for text types
on the frontend (never `text/event-stream` — it would buffer SSE; never `/api/`,
where the gzip filter would weaken the backend's ETags and break `If-Match`), a
51m body cap, `/` to the frontend and `/api/` to the backend with a 300s read
timeout for the streaming export. `docker/nginx/entrypoint.sh` copies it into place and runs `nginx -t`
before starting, so a broken config fails with the parse error in the log rather
than restarting repeatedly.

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
