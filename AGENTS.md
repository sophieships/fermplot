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

### When to Commit
- **Commit early and often** - small, frequent commits
- **One logical change per commit** - atomic commits
- **Don't commit broken code** to main branches
- **Test before committing**

### Commit Message Structure
```
<type>(<scope>): <subject>

<body>

<footer>
```

### Subject Line Rules
- **Keep under 50 characters**
- **Use imperative mood** ("Add feature" not "Added feature")
- **No period at the end**
- **Capitalize first letter**

### Conventional Commits Types
- `feat:` - New features
- `fix:` - Bug fixes
- `docs:` - Documentation changes
- `style:` - Code style changes (formatting, etc.)
- `refactor:` - Code refactoring without functional changes
- `test:` - Adding or updating tests
- `chore:` - Build process, dependencies, tooling

### Examples

#### Good Commits
```
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
refactor(utils): extract common validation logic
```

#### Bad Commits
```
fixed stuff
WIP
updated files
More changes
```

### Message Body Best Practices
- Explain the "why" not just the "what"
- Wrap at 72 characters
- Reference issues, when relevant: `Closes #123` or `Fixes #456`
- For breaking changes: `BREAKING CHANGE: description`

### Quick Reference
- Each commit = one logical change
- Clear, descriptive messages
- Link to issues when relevant
- Test before committing
