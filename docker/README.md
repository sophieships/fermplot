# FermPlot Docker Operations

Complete Docker deployment and operations guide for FermPlot development and production.

## Compose Modes Overview

- **Base + Dev**: Hot reload, bind mounts for source, exposed ports for development
- **Base + Prod**: Optimized runner, no bind mounts, reverse proxy via Nginx

## Quick Start

### Development Mode (Recommended)

```bash
# Build and start development environment
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

# Access the application
# Frontend: http://localhost:3100
# Backend API: http://localhost:8100
```

The development backend migrates the database, reconciles identities and the
metric catalog, and defaults to `DEV_DATA_PROFILE=minimal`: the eight-run
Development Sandbox only. Set `DEV_DATA_PROFILE=demo` to add the 12-run
Fictional Company History preview, `scale` to generate/load the 1,000-run
history, or `none` to load no corpus. Existing matching loads are preserved and
skipped.

### Production-like Mode

```bash
# Build and start production-like environment
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d --build

# Access via Nginx
# Frontend: http://localhost:8080
# Backend: Internal only (proxied by Nginx)
```

Two things this mode now needs. `--build` forces a build of your working tree:
the prod overlay names the published GHCR images, so without it compose reuses
whatever is already tagged locally, or pulls the published image. And
`--env-file .env.prod` is what feeds the `${...}` values in the overlay -
`env_file:` populates containers but is never read for interpolation. Without the
flag compose interpolates from `.env` instead, so `DATABASE_URL` and the
`POSTGRES_*` values become the development ones, or empty strings if there is no
`.env`, and either way they override what `.env.prod` sets. Copy
`.env.prod.example` to `.env.prod` first.

The nginx container publishes on `127.0.0.1:8080` only, because on the deploy
host a host nginx owns ports 80 and 443 and terminates TLS in front of it
(`docker/nginx/app-vhost.example.conf`).

## Development Operations

### Database Access (pgAdmin)

To connect to the development PostgreSQL database from pgAdmin running on your host, the `db` service is exposed on host port `5532` (the container still listens on `5432`).

Steps:

```bash
# Rebuild and start dev stack with DB port published
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

# Verify port mapping (optional)
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps
```

pgAdmin connection settings:
- Host: `localhost`
- Port: `5532`
- Username: `fermplot`
- Password: `fermplot`
- Database: `fermplot`

Notes:
- The backend continues to connect over the internal Docker network at `db:5432`; no code changes are required.
- If port `5532` is in use, adjust the mapping in `docker-compose.dev.yml`.

### Build and Deploy

```bash
# Build with timestamped image tag
IMAGE_TAG=dev-$(date +%s) \
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml build --no-cache backend frontend

# Start services with same tag
IMAGE_TAG=$IMAGE_TAG \
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d
```

### Configuration Preview

Always preview merged configurations before deployment:

```bash
# Preview development configuration
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml config > merged-dev.yml

# Preview production configuration  
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml config > merged-prod.yml
```

### Status and Logs

```bash
# Check service status
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps

# Follow logs for specific services
docker logs -f fermplot-frontend
docker logs -f fermplot-backend

# Follow all logs
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml logs -f
```

### Teardown

```bash
# Stop and remove development containers
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down

# Stop and remove production containers
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml down
```

## Production Deployment

### Publishing Images

The images the deploy host runs are built and pushed from a workstation, not from
CI. `docker-compose.prod.yml` names them, so the host pulls rather than builds:

```bash
make publish-images
```

That builds `linux/arm64` and `linux/amd64` and pushes both to
`ghcr.io/sophieships/fermplot-{backend,frontend}`. `make help` shows the one-time
GHCR login it needs.

The frontend half needs `.env.publish` (`cp .env.publish.example .env.publish`):
Next compiles every `NEXT_PUBLIC_*` value into the bundle, so the published image
takes them from there as build args and nothing on the deploy host can change
them afterwards. The target refuses to run without the file rather than shipping
an image full of in-app defaults.

### Host TLS

`docker/nginx/app-vhost.example.conf` is the host-nginx server block for
`beta.fermplot.com`: it terminates TLS with a Cloudflare Origin CA certificate,
restores the visitor IP from `CF-Connecting-IP`, and proxies to the compose nginx
on `127.0.0.1:8080`. Its header comment carries the install steps. The container
nginx stays plaintext on loopback and terminates nothing.

### Build and Deploy Production

These commands build a production-like stack locally; they do not produce the
published images, and the local frontend build passes no `NEXT_PUBLIC_*` build
args, so it compiles the in-app defaults. A published image gets those values
from `.env.publish` — see *Publishing Images* above.

```bash
# One exported tag for both commands: a command-prefix assignment would not
# survive to the second one, and `up` would then run :latest from the registry
# instead of what was just built.
export IMAGE_TAG=prod-$(date +%s)

docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml build --no-cache backend frontend
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

On the deploy host the same overlay runs with a published tag and no build step.
`IMAGE_TAG` there comes from `.env.prod` via `--env-file` (empty = `:latest`,
a `sha-<short>` tag = a pinned rollback). Do not export `IMAGE_TAG` in that
shell: an exported value outranks `--env-file`, so a pinned rollback in
`.env.prod` would be ignored without a word.

```bash
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml pull
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

### Access Points

- **Frontend**: `http://127.0.0.1:8080` (behind the host nginx in production)
- **Backend**: Internal only (proxied through Nginx at `/api/*`)

## Health Checks and Monitoring

### Service Health Checks

```bash
# Check all container status  
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps

# Detailed health inspection
docker inspect --format='{{json .State.Health}}' fermplot-backend
docker inspect --format='{{json .State.Health}}' fermplot-frontend
```

### Application Health

```bash
# Backend health check (from inside container)
docker exec fermplot-backend sh -lc "python - <<'PY'
import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health', timeout=5).read())
PY"

# Frontend health check (from inside container)  
docker exec fermplot-frontend sh -lc "[ -f /app/server.js ] && node -v && ls -la /app | sed -n '1,40p'"
```

### Log Analysis

```bash
# View recent logs
docker logs --tail 50 fermplot-backend
docker logs --tail 50 fermplot-frontend

# Follow logs in real-time
docker logs -f fermplot-backend

# All services logs with timestamps
docker compose logs -f -t
```

## Environment Configuration

### Environment Variables

Key environment variables for deployment:

```bash
# Database
DATABASE_URL=postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/fermplot
MIGRATION_DATABASE_URL=postgresql+psycopg://${DB_OWNER}:${DB_OWNER_PASSWORD}@db:5432/fermplot

# Development corpus: none | minimal | demo | scale
DEV_DATA_PROFILE=minimal

# File uploads (absolute: the volume is mounted at this path in the container)
UPLOAD_STORAGE_DIR=/app/storage/uploads

# CORS (comma-separated origins)
ALLOWED_ORIGINS=http://localhost:3100,https://fermplot.com

# Server configuration
HOST=0.0.0.0
PORT=8000
```

### Volume Mounts

- **Development**: Source code bind mounts for hot reload
- **Production**: Named volumes for data persistence
- **Data Volume**: `fermplot_data` - Database files
- **Upload Volume**: `fermplot_uploads` - Uploaded CSV files

## Data Persistence

### Backup Operations

Backup database and uploads:

```bash
# Backup database volume
docker run --rm \
  -v fermplot_data:/data:ro \
  -v "$PWD":/backup \
  alpine sh -c "tar -czf /backup/fermplot_data_$(date +%F).tgz -C /data ."

# Backup uploads volume
docker run --rm \
  -v fermplot_uploads:/data:ro \
  -v "$PWD":/backup \
  alpine sh -c "tar -czf /backup/fermplot_uploads_$(date +%F).tgz -C /data ."
```

### Restore Operations

```bash
# Restore database
docker volume create fermplot_data
docker run --rm \
  -v fermplot_data:/data \
  -v "$PWD":/backup \
  alpine sh -c "tar -xzf /backup/fermplot_data_YYYY-MM-DD.tgz -C /data"

# Restore uploads
docker volume create fermplot_uploads  
docker run --rm \
  -v fermplot_uploads:/data \
  -v "$PWD":/backup \
  alpine sh -c "tar -xzf /backup/fermplot_uploads_YYYY-MM-DD.tgz -C /data"
```

## Troubleshooting

### Common Issues

1. **Frontend waiting on backend**
   ```bash
   # Check backend health endpoint accessibility
   docker exec fermplot-backend curl http://localhost:8000/health
   
   # Verify network connectivity
   docker exec fermplot-frontend curl http://backend:8000/health
   ```

2. **CORS errors**
   ```bash
   # Check ALLOWED_ORIGINS environment variable
   docker exec fermplot-backend printenv ALLOWED_ORIGINS
   
   # Restart with correct CORS settings
   ALLOWED_ORIGINS="http://localhost:3100,https://fermplot.com" \
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d
   ```

3. **File upload issues**
   ```bash
   # Check upload directory permissions
   docker exec fermplot-backend ls -la /app/storage/uploads

   # Verify UPLOAD_STORAGE_DIR environment
   docker exec fermplot-backend printenv UPLOAD_STORAGE_DIR
   ```

### Complete Rebuild

For troubleshooting issues requiring a fresh start:

```bash
# Development environment clean rebuild
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down -v --remove-orphans
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml build --no-cache
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d

# Production environment clean rebuild  
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml down -v --remove-orphans
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml build --no-cache  
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

### Performance Tuning

Monitor resource usage:

```bash
# Container resource usage
docker stats fermplot-backend fermplot-frontend

# Detailed container inspection
docker exec fermplot-backend top
docker exec fermplot-backend df -h
```

## Security Considerations

### Production Security

- Backend is only accessible through Nginx proxy
- CORS origins should be configured for production domains
- Configure API-key/service-principal credentials for production deployments
- File uploads are sandboxed within containers
- Database files are persisted in Docker volumes

### Development Security

- Development mode exposes backend directly for debugging
- Bind mounts allow local development
- Hot reload enabled for rapid development cycles

## Compression (Production)

Enable gzip in Nginx to reduce payload size for text assets (HTML, JS, CSS, JSON, SVG) and improve load times:

Already configured in `docker/nginx/nginx.conf.template`, which the nginx container copies into place at start:
- `gzip on;`
- `gzip_comp_level 2;`
- `gzip_min_length 1024;`
- `gzip_vary on;`
- `gzip_proxied any;`
- `gzip_types …` (restricted to text MIME types)

Notes:
- Avoid including `text/event-stream` in `gzip_types` to prevent buffering Server‑Sent Events. If you add an SSE endpoint, disable gzip in that `location` block.
- Keep compression level modest (2–3) to balance CPU and savings.

### Validate Compression

After starting the prod-like stack:

```bash
# Start production-like
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml up -d --build

# Check homepage is gzipped
curl -sI -H 'Accept-Encoding: gzip' http://localhost:8080/ | grep -i 'content-encoding\|vary'

# Check a static Next.js chunk is gzipped (adjust path as needed)
curl -sI -H 'Accept-Encoding: gzip' http://localhost:8080/_next/static/ | head -n 20

# Check public API JSON is gzipped
curl -sI -H 'Accept-Encoding: gzip' http://localhost:8080/api/metrics | grep -i 'content-encoding\|vary'
```

Expect `Content-Encoding: gzip` and `Vary: Accept-Encoding` for text responses.

## Integration Testing

Test the complete Docker stack:

```bash
# Start development environment
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d

# Test frontend accessibility
curl -f http://localhost:3100 || echo "Frontend not accessible"

# Test backend API
curl -f http://localhost:8100/health || echo "Backend not accessible"

# Test file upload (requires sample file)
curl -X POST -F "file=@backend/sample-data/synthetic_data_01.csv" \
  http://localhost:8100/api/upload

# Cleanup after testing
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down -v
```
