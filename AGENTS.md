# FermPlot – Agent Operations Guide

This file captures the canonical commands and checks for running the stack in development and production (Compose) and documents our commit hygiene.

## Compose Modes

- Base + Dev: hot reload, bind mounts for source, exposed ports.
- Base + Prod: optimized runner, no bind mounts, reverse proxy via Nginx.

Always preview merges:
```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml config > merged-dev.yml
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml config > merged-prod.yml
```

## Development

Build and run:
```bash
IMAGE_TAG=dev-$(date +%s) \
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml build --no-cache backend frontend

IMAGE_TAG=$IMAGE_TAG \
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d
```

Check status and logs:
```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml ps
docker logs -f fermplot-frontend
docker logs -f fermplot-backend
```

Teardown (dev):
```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down -v --remove-orphans
```

## Production-like

Build and run:
```bash
IMAGE_TAG=prod-$(date +%s) \
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml build --no-cache backend frontend

IMAGE_TAG=$IMAGE_TAG \
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml up -d
```

Access:
- Frontend via Nginx: http://localhost or http://localhost:3000
- Backend is internal (proxied by Nginx)

Teardown (prod):
```bash
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml down -v --remove-orphans
```

## Sanity Checks

Frontend (prod):
```bash
docker exec fermplot-frontend sh -lc "[ -f /app/server.js ] && node -v && ls -la /app | sed -n '1,40p'"
```

Backend health:
```bash
docker exec fermplot-backend sh -lc "python - <<'PY'\nimport urllib.request; print(urllib.request.urlopen('http://localhost:8000/health', timeout=5).read())\nPY"
```

## Commit Hygiene

Strive for small, focused commits. Use conventional prefixes.

Examples:
```
feat(docker): add base/dev/prod compose split
fix(frontend): ensure server.js path in runner image
docs(ops): update README with base/dev/prod commands
refactor(compose): remove dev bind mounts from prod flow
chore(ci): add compose config validation step
```

Suggested common prefixes:
```
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
style(components): fix indentation in header
refactor(utils): extract common validation logic
test(auth): add integration tests for login flow
chore(deps): update React to v18.2.0
```

