# fermPlot Docker Operations

Local Docker Compose only. Production deployment, TLS, backups, and rollback live in
[`docs/ops/deploy-production.md`](../docs/ops/deploy-production.md).

## Development mode

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
# Frontend http://localhost:3100 | Backend http://localhost:8100 | Postgres localhost:5532 (fermplot/fermplot/fermplot)
```

On startup the backend migrates the database, reconciles identities and metrics, and loads
`DEV_DATA_PROFILE` (`demo` by default = sandbox + 12-run history; alternatives: `minimal`,
`scale`, `none`). Existing matching loads are skipped. No `.env` file is required.

The `worker` service runs ingestion, response jobs, artifact materializations, and
previews. API, worker, and operator containers must share the storage parent volume
containing uploads and retained-file exclusion locks.

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml logs -f
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down          # -v wipes volumes
```

## Production-like mode (locally)

Tests the production Compose overlay locally (nginx listens on `http://127.0.0.1:8080`):

```bash
cp .env.prod.example .env.prod
echo 'FERMPLOT_DATA_ROOT=./.data' >> .env.prod   # macOS Docker Desktop cannot bind /srv
echo "JWT_SECRET=$(openssl rand -hex 32)" >> .env.prod   # required when AUTH_MODE=jwt
export IMAGE_TAG=prod-$(date +%s)
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml build --no-cache backend frontend
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

- Always pass `--env-file .env.prod` (Compose does not interpolate `${...}` from
  `env_file:`).
- Export one `IMAGE_TAG` locally so `build` and `up` match; **never** export `IMAGE_TAG`
  on the deploy host (it overrides `.env.prod` and breaks rollback tags).

## Nginx and health checks

- `docker/nginx/nginx.conf.template` routes `/` to frontend and `/api/` to backend (51m
  body limit, 300s read timeout for streaming exports). Gzip excludes `text/event-stream`
  (avoids SSE buffering) and `/api/` (avoids weakening backend ETags for `If-Match`).
  `docker/nginx/entrypoint.sh` validates config with `nginx -t` before starting.
- `docker/nginx/app-vhost.example.conf` is the host nginx TLS vhost template for the
  deploy host, not part of Compose.

```bash
docker inspect --format='{{json .State.Health}}' fermplot-backend
# /health is at app root, not under /api/:
docker exec fermplot-backend python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health', timeout=5).read())"
```

Common checks: inspect `ALLOWED_ORIGINS` (CORS + cookie auth trusted origins) for
CORS/CSRF refusals, and verify `/app/storage/uploads` is owned by the image's `appuser`
(`uid 999`), not `root`.
