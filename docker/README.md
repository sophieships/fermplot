# FermPlot Docker Deployment

## Quick Start

1. Development (hot reload):
   ```bash
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
   ```

2. Access the application:
   - Frontend: http://localhost:3000
   - Backend API: http://localhost:8000

## Development Mode

2. Production-like:
```bash
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml up -d --build
```

## Production Deployment

1. Copy environment template:
   ```bash
   cp .env.example .env
   ```

2. Update environment variables in `.env`

3. Access:
   - Frontend: http://localhost:3000
   - Backend API: http://localhost:8000

## Data Persistence

- Database: `fermplot_data` volume
- Uploaded files: `fermplot_uploads` volume

## Health Checks

The backend includes health checks. Check status:
```bash
docker compose ps
```

## Troubleshooting

- View logs: `docker compose logs [service]`
- Tail logs: `docker compose logs -f [service]`
- Rebuild (dev): `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up --build --force-recreate`
- Clean volumes: `docker compose down -v`
- Check service health: `docker compose ps`
- Inspect container health detail: `docker inspect --format='{{json .State.Health}}' <container>`
- If frontend waits on backend too long, ensure backend health endpoint is reachable at `http://backend:8000/health`.
- Verify environment: set `ALLOWED_ORIGINS` (comma-separated) for CORS and `UPLOAD_DIR` if customizing uploads path.
- For a clean rebuild (dev): `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down -v && docker compose -f docker-compose.base.yml -f docker-compose.dev.yml build --no-cache && docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d`

## Backup & Restore (Optional)

Backup a named volume (example: `fermplot_data`):

```bash
docker run --rm \
  -v fermplot_data:/data:ro \
  -v "$PWD":/backup \
  alpine sh -c "tar -czf /backup/fermplot_data_$(date +%F).tgz -C /data ."
```

Restore into a fresh volume:

```bash
docker volume create fermplot_data
docker run --rm \
  -v fermplot_data:/data \
  -v "$PWD":/backup \
  alpine sh -c "tar -xzf /backup/fermplot_data_YYYY-MM-DD.tgz -C /data"
```
