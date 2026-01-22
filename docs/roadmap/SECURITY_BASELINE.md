# Security Baseline (Pre-Phase 1)

Purpose: define the minimum security controls required before Phase 1
implementation begins, while preserving fast local development workflows.

This baseline is intentionally lightweight: it provides a safe default for
production and flexible overrides for development.

## Principles

- Secure by default in production.
- Explicit, documented dev overrides only (no hidden bypasses).
- Authentication required for all mutating endpoints outside dev.
- Auditability starts early (append-only logs).

## Required Before Phase 1

1) Secrets management
- Remove hardcoded credentials from `docker-compose.prod.yml`.
- Use Docker secrets or environment files not committed to git (e.g., `.env.prod`).
- Keep a sanitized example file (e.g., `.env.prod.example`) in repo for setup.
- Create `.env.prod` from the example before running production compose.
- Rotate existing credentials once removed from git history.
  - Update `.env.prod` with new values.
  - Rotate database role passwords and API keys.
  - Restart affected services to pick up new secrets.

2) Authentication (minimal)
- Implement an auth middleware with environment-driven modes:
  - `AUTH_MODE=api_key` (default for prod)
  - `AUTH_MODE=disabled` (dev only; gated by `ENV=development`)
  - `AUTH_MODE=jwt` (optional future extension)
- Require auth for all mutating endpoints (`POST`, `PUT`, `PATCH`, `DELETE`).
- Document how to generate and load dev keys.

3) Audit logging (minimal)
- Add an append-only `audit_logs` table.
- Capture actor, action type, target type/id, timestamp, and before/after when
  applicable.
- For dev, allow "system" actor with minimal metadata.

4) Time provenance
- Preserve `ts_raw`, `ts_utc`, `time_source`, and `timezone` on ingest.
- Keep `time_hours` as a derived field for UI/analysis.

5) Upload hardening
- Validate MIME type for CSV uploads.
- Add formula injection mitigation for any exported CSV content.
- Add rate limiting for upload endpoints.

6) Request bounds
- Enforce bounds on `max_points` and any list-length parameters.

7) CORS policy
- Restrict methods/headers in production.
- Allow broader settings in development with explicit config.

8) TLS termination
- Document where TLS is terminated (nginx vs external load balancer).
- Allow HTTP in dev; require HTTPS in production.

## Developer Experience (DX) Requirements

To avoid repeated login during local testing:

- Provide a dev auth mode:
  - `AUTH_MODE=disabled` only when `ENV=development`.
  - Any other environment must reject `AUTH_MODE=disabled`.
- Provide a default local API key path:
  - `AUTH_MODE=api_key`
  - `DEV_API_KEY` in `.env.local` (gitignored)
- Provide a single place in docs to set dev env vars.

Example dev env:
```
ENV=development
AUTH_MODE=disabled
ALLOWED_ORIGINS=http://localhost:3100
```

Example prod env:
```
ENV=production
AUTH_MODE=api_key
API_KEY_HASH=...
ALLOWED_ORIGINS=https://fermplot.com
```

## Out of Scope (Deferred)

- Full RBAC with fine-grained permissions
- E-signatures
- Multi-tenant isolation

These are covered in later phases but should not block Phase 1 if the baseline
above is in place.
