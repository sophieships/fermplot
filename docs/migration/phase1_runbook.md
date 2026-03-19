# Phase 1 Migration Runbook

This runbook documents the migration process for Phase 1: Domain Model Expansion & Security Baseline.

## Overview

Phase 1 introduces:
- Authentication middleware with API key support
- Rate limiting
- Audit logging with append-only enforcement
- Domain models: Experiment, Run, RunEvent, DataSource
- Time provenance fields on Measurement
- Run-centric API endpoints

## Pre-Migration Checklist

- [ ] **Backup database**: Create a full database dump
  ```bash
  pg_dump -U fermplot -h localhost fermplot > backup_$(date +%Y%m%d_%H%M%S).sql
  ```

- [ ] **Verify current schema version**
  ```bash
  docker exec -it fermplot-backend alembic current
  ```

- [ ] **Review pending migrations**
  ```bash
  docker exec -it fermplot-backend alembic history --verbose
  ```

- [ ] **Stop application services** (optional, for zero-downtime see below)
  ```bash
  docker compose down backend frontend
  ```

- [ ] **Notify stakeholders** of maintenance window

## Database Role Setup

Phase 1 introduces DB role separation for security:
- `fermplot` (owner): Used for migrations
- `fermplot_app` (limited): Used for application runtime

### Create Application Role

Connect as the PostgreSQL superuser or `fermplot` owner:

```sql
-- Create limited application role
CREATE ROLE fermplot_app WITH LOGIN PASSWORD 'your-secure-password';

-- Grant schema usage
GRANT USAGE ON SCHEMA public TO fermplot_app;

-- Grant full access to existing tables
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO fermplot_app;

-- Grant sequence usage for auto-increment columns
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fermplot_app;

-- Set default privileges for future tables
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fermplot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO fermplot_app;
```

### Restrict Audit Log Access

After running migrations (which create the audit_logs table):

```sql
-- Remove UPDATE and DELETE from audit_logs for app role
REVOKE UPDATE, DELETE ON audit_logs FROM fermplot_app;
```

## Migration Steps

### 1. Run Alembic Migrations

**Important**: Run migrations using the `fermplot` owner role, not `fermplot_app`.
The container entrypoint will skip migrations when `DATABASE_URL` uses
`fermplot_app`; set `MIGRATION_DATABASE_URL` explicitly if you want
entrypoint-driven migrations.

```bash
# Set DATABASE_URL to use owner role
export DATABASE_URL="postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@localhost:5432/fermplot"

# Run migrations
cd backend
alembic upgrade head
```

If you rely on container startup to run migrations, set:
```bash
export MIGRATION_DATABASE_URL="postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/fermplot"
```

Expected migrations:
- `0006_security_baseline.py` - Audit logs table
- `0007_domain_model_expansion.py` - Experiments and Runs tables
- `0007b_run_events_data_sources.py` - RunEvents and DataSources tables
- `0008_measurement_time_fields.py` - Time provenance fields on Measurements

### 2. Verify Schema

```bash
docker exec -it fermplot-db psql -U fermplot -c "\dt"
```

Expected new tables:
- `audit_logs`
- `experiments`
- `runs`
- `run_events`
- `data_sources`

Verify Measurement columns:
```bash
docker exec -it fermplot-db psql -U fermplot -c "\d measurements"
```

New columns: `run_id`, `ts_utc`, `ts_raw`, `time_source`, `timezone`

### 3. Apply Audit Log Restrictions

```bash
docker exec -it fermplot-db psql -U fermplot -c "REVOKE UPDATE, DELETE ON audit_logs FROM fermplot_app;"
```

## API Key Configuration

### Generate API Key

```bash
# Generate a random 32-byte API key
API_KEY=$(openssl rand -hex 32)
echo "API_KEY: $API_KEY"

# Generate the SHA256 hash for backend verification
API_KEY_HASH=$(echo -n "$API_KEY" | shasum -a 256 | cut -d' ' -f1)
echo "API_KEY_HASH: $API_KEY_HASH"
```

### Configure Services

1. **Backend** (via environment or `.env` file):
   ```bash
   ENV=production
   AUTH_MODE=api_key
   API_KEY_HASH=<sha256-hash-from-above>
   ```

2. **Nginx** (for proxy injection):
   ```bash
   API_KEY=<raw-api-key>
   ```

3. **docker-compose.prod.yml** already configured to pass `API_KEY` to nginx.

### Verify Authentication

```bash
# Should return 401 without key
curl -X POST http://localhost:8000/api/upload

# Should succeed with key (via nginx proxy)
curl -X POST http://localhost:3100/api/upload -F "file=@test.csv"
```

## Data Backfill

### Run Backfill Script

The backfill creates Run records for existing UploadedFiles and links Measurements.

```bash
# Preview changes (dry run)
cd backend
python scripts/backfill_runs.py --dry-run

# Apply changes
python scripts/backfill_runs.py
```

### Verify Backfill

```bash
# Check for remaining orphan files
python scripts/backfill_runs.py --verify-only
```

Or via SQL:
```sql
-- Should return 0
SELECT COUNT(*) FROM measurements WHERE run_id IS NULL AND file_id IS NOT NULL;

-- Should match uploaded_files count
SELECT COUNT(*) FROM runs;
SELECT COUNT(*) FROM data_sources;
```

## Rollback Procedure

### Quick Rollback (Schema Only)

```bash
# Rollback to pre-Phase 1
cd backend
alembic downgrade 0005  # Adjust version as needed
```

### Full Rollback (With Data Restore)

1. Stop services
2. Restore database from backup
3. Verify schema version
4. Restart services

```bash
docker compose down
psql -U fermplot -h localhost fermplot < backup_YYYYMMDD_HHMMSS.sql
docker compose up -d
```

## TLS Configuration

### Production TLS Termination

For production deployments, TLS should be terminated at the reverse proxy layer (nginx or load balancer).

#### Option 1: nginx with Let's Encrypt (Certbot)

```bash
# Install certbot
apt-get install certbot python3-certbot-nginx

# Obtain certificate
certbot --nginx -d fermplot.example.com
```

Update `nginx.conf.template`:
```nginx
server {
    listen 443 ssl;
    server_name fermplot.example.com;

    ssl_certificate /etc/letsencrypt/live/fermplot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/fermplot.example.com/privkey.pem;

    # ... rest of config
}

# Redirect HTTP to HTTPS
server {
    listen 80;
    server_name fermplot.example.com;
    return 301 https://$server_name$request_uri;
}
```

#### Option 2: Cloud Load Balancer

For AWS ALB, GCP Load Balancer, or similar:
- Configure TLS termination at the load balancer
- Backend services communicate over HTTP within the private network
- Ensure `X-Forwarded-Proto` header is passed for HTTPS detection

#### Security Headers

Add to nginx configuration:
```nginx
# HSTS (only enable after confirming HTTPS works)
add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;

# Prevent clickjacking
add_header X-Frame-Options "SAMEORIGIN" always;

# Prevent MIME type sniffing
add_header X-Content-Type-Options "nosniff" always;

# XSS protection
add_header X-XSS-Protection "1; mode=block" always;
```

## Verification Queries

### Post-Migration Health Checks

```sql
-- Verify all tables exist
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public'
AND table_name IN ('audit_logs', 'experiments', 'runs', 'run_events', 'data_sources');

-- Verify constraints
SELECT conname, contype FROM pg_constraint
WHERE conrelid = 'measurements'::regclass;

-- Verify indexes
SELECT indexname FROM pg_indexes
WHERE tablename = 'measurements'
AND indexname LIKE '%run%';
```

### Data Integrity Checks

```sql
-- All measurements should have run_id after backfill
SELECT COUNT(*) as orphan_measurements
FROM measurements
WHERE run_id IS NULL AND file_id IS NOT NULL;

-- Each run should have a data_source
SELECT r.id, r.name
FROM runs r
LEFT JOIN data_sources ds ON r.id = ds.run_id
WHERE ds.id IS NULL;
```

## Troubleshooting

### Common Issues

1. **AUTH_MODE=disabled in production**
   - Error: "AUTH_MODE=disabled only allowed when ENV=development"
   - Fix: Set `AUTH_MODE=api_key` and configure `API_KEY_HASH`

2. **Rate limiting errors (429)**
   - Default limits: upload (5/min), data (100/min), write (30/min)
   - Adjust via environment: `RATE_LIMIT_UPLOAD=10/minute`

3. **Migration fails with role error**
   - Ensure running migrations with `fermplot` owner role
   - Check DATABASE_URL uses correct credentials

4. **Backfill script errors**
   - Verify DATABASE_URL is set
   - Run with `--dry-run` first to preview
   - Check logs for specific error messages
