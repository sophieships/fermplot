# FermPlot API

REST API under `/api`. The generated OpenAPI UI (`/docs`, `/redoc` on the running server)
is the reference for request and response schemas. This document covers behavior outside
the schema. It describes authentication, workspace scoping, rate limits, and the rules
for each route family.

Base URL: `http://localhost:8100` on the compose stack, `http://localhost:8000` under
native uvicorn. Examples below use 8100.

## Authentication

`require_auth` (`backend/app/auth/authentication.py`) resolves the authenticated principal that
`/api/*` routes require. The exceptions include `POST /api/auth/login`, `/logout`,
`/refresh`, `/request-access`, `/forgot-password`, `/password-reset`, `/accept-invite`, and
`/demo`. They also include the two `GET` token previews (`/api/auth/invite`,
`/api/auth/password-reset`) and `GET /api/auth/demo`.

`GET /api/auth/mode` is public and returns only the configured `mode`. `GET /` and
`GET /health` are public. The principal (`backend/app/schemas/auth.py`, `Principal`) is a
user or a service principal. The server records the principal on every audited write.

`AUTH_MODE` selects the credential:

- `jwt` (default): the `fermplot_access` cookie, or `Authorization: Bearer <token>` for clients
  without cookies. A missing, expired, tampered, wrong-type or unknown-subject token is
  `401` with `WWW-Authenticate: Bearer`; a deactivated account is `401 Principal deactivated`.
- `disabled`: development only, with the `X-Dev-Persona` header selecting a seeded
  persona (`docs/workspace-demo-runbook.md`).

A credential beginning `fp_`, in either `Authorization: Bearer` or `X-API-Key`, selects
delegated authentication instead, whatever `AUTH_MODE` says and whatever ambient cookie
the request carries. See "Delegated credentials" below.

### Sessions

`POST /api/auth/login` verifies `{email, password}` and sets two `httpOnly`,
`SameSite=Lax` cookies (`Secure` whenever `ENV` is not `development`). It sets
`fermplot_access` at `Path=/` with `JWT_ACCESS_TTL_SECONDS` (default 15 minutes). It sets
`fermplot_refresh` at `Path=/api/auth` with `JWT_REFRESH_TTL_SECONDS` (default 14 days).

Every refusal has the same `401 {"code": "invalid_credentials"}`. The server
checks the password for both known and unknown email addresses. This keeps the timing from
distinguishing an unknown email from a wrong password. Outside `AUTH_MODE=jwt`, `/login` and `/refresh` answer
`503 {"code": "session_login_unavailable"}`. `/logout` always works and returns `204`.

`POST /api/auth/refresh` rotates both tokens against the stored `user_sessions` family.
The route accepts only the family's current refresh token. If the caller presents a
token the family already replaced, the route revokes the whole family. Any refusal returns
`401 {"code": "invalid_refresh_token"}` and clears both cookies. `/logout` clears the
cookies and revokes the family its refresh cookie names.

For each request, the server reads the family its access token names. The server rejects
access tokens from a family after revocation, after its refresh window, or when the family
exceeds `JWT_SESSION_TTL_SECONDS` (default 30 days from sign-in). The server returns the
same `401` as for an expired token. It also refuses refresh for that family.

### Demo session

`DEMO_USER_EMAIL` names a read-only demo account. `POST /api/auth/demo` starts an ordinary
session for it, with the same cookies as `/login` and no credentials. It answers `404`
when `DEMO_USER_EMAIL` is unset. An eligible demo account is active, has no password or
platform role, and has exactly one active membership, `viewer`, in an active workspace.
If the account does not meet these conditions, the route returns
`503 {"code": "demo_unavailable"}` with no cookies. It answers `409 {"code": "signed_in"}`
with no cookies when the request carries a live session of another account.

`GET /api/auth/demo` answers `{"available": bool}` from the same check. The principal
carries `demo: true` and `email: null`. You cannot refresh a demo session older than
`DEMO_SESSION_HOURS` (default 4) or once the account fails the eligibility check. That
failure also revokes the account's sessions.

The server keys the demo rate budget by principal and client address. `/forgot-password`
never mails the demo address.

### Invites and password reset

Both give the person a signed single-use link (`app/core/tokens.py`). The token carries a
fingerprint of the account's current password hash. Setting the password retires the
link. The server refuses a replay of the link with `400`.

- Invite (`JWT_INVITE_TTL_SECONDS`, default 7 days): issued by approving an access request
  (`POST /api/access-requests/{id}/approve`) or by `POST /api/users/{id}/invite`; previewed
  with `GET /api/auth/invite?token=` and accepted with `POST /api/auth/accept-invite`
  (page `/invite/accept?token=`).
- Password reset (`JWT_PASSWORD_RESET_TTL_SECONDS`, default 1 hour):
  `POST /api/auth/forgot-password` answers `202` for every well-formed address and mails a
  link only when an active account matches. `GET /api/auth/password-reset?token=` previews
  the account; `POST /api/auth/password-reset` sets the password and starts a session
  (page `/reset-password?token=`).
- `POST /api/auth/request-access` is the public sign-up form; it writes an
  `access_requests` row and mails `ACCESS_REQUEST_NOTIFY_TO`.

Mail goes through `app/core/mail.py` (`EMAIL_BACKEND=console|ses|disabled`). In the SES
sandbox only verified recipients receive anything.

### Cross-origin requests

`TrustedOriginMiddleware` (`backend/app/main.py`) refuses every unsafe method on every
router when `Origin` (falling back to `Referer`) matches neither the deployment's own
origin nor `ALLOWED_ORIGINS`: `403 {"code": "untrusted_origin"}`, including `Origin: null`.
The middleware allows a request with no origin header. That is an API client request
with a Bearer token. The request carries no cookie a foreign site could use.
`ALLOWED_ORIGINS` is also the CORS list.

### Workspaces

`X-Workspace-ID` is the only workspace selector; the server resolves context and a body
never chooses an owner. The server returns the following errors.

- A malformed UUID returns `422`.
- Several active memberships with no header return `409 workspace_context_required`.
- Unknown, inactive, archived, quarantined, non-member or hidden objects return a generic `404`.
- An insufficient role on a visible object returns `403 workspace_permission_denied`.

Roles are viewer < technician < scientist < admin. The
route classification is `docs/contracts/workspace-route-permissions.json`; the boundary
is `docs/contracts/workspace-ownership.md`.
The principal's `example_workspace_id` is the workspace `DEMO_WORKSPACE_SLUG` names when
the principal is a member of it, and `null` otherwise.

## Rate limits

SlowAPI (`backend/app/core/rate_limit.py`), keyed on the client IP (first `X-Forwarded-For`
entry when present). Each default is overridable by its environment variable; exceeding
one returns `429` with `Retry-After: 60` and `{"detail": "Rate limit exceeded", "limit": ...}`.
The per-route mapping is the `@limiter.limit` decorator on each handler under
`backend/app/api/endpoints/`.

| Variable | Default | Applies to |
| --- | --- | --- |
| `RATE_LIMIT_UPLOAD` | `5/minute` | `POST /api/upload` |
| `RATE_LIMIT_STAGE` | `120/minute` | `POST /api/source-files` |
| `RATE_LIMIT_DATA` | `100/minute` | Ordinary authenticated reads across access requests, activity, analysis, assays, audit, curation, data, docs, experiments, ingestions, mappings, metrics, runs, samples, settings, units, upload limits and users; also `POST /api/runs/compare` and the typed scientific queries |
| `RATE_LIMIT_WRITE` | `30/minute` | Access-request decisions, browser error reports (per client), curation, ingestion retry/reprocess, and writes for mappings, metrics, units, settings, runs, events, phases, samples, assays, users, invites, and memberships |
| `RATE_LIMIT_AUTH` | `60/minute` | `GET /api/auth/me`, `/mode`, `/demo`, invite and password-reset token previews; `POST /api/auth/logout`, `/refresh` |
| `RATE_LIMIT_LOGIN` | `10/minute` | `POST /api/auth/login`, `/demo`, `/accept-invite`, `/password-reset` |
| `RATE_LIMIT_ACCESS_REQUEST` | `5/minute` | `POST /api/auth/request-access` |
| `RATE_LIMIT_PASSWORD_RESET` | `5/minute` | `POST /api/auth/forgot-password` |
| `RATE_LIMIT_QUERY` | `20/minute` | Source-profile and source-file preview reads |

## Errors

Errors are `{"detail": ...}`; where a client needs to branch, `detail` is an object with a
`code` (`workspace_context_required`, `invalid_credentials`, `source_file_missing`, ...).
The server uses these status codes.

- `400` for invalid input.
- `401` for unauthenticated requests.
- `403` for forbidden requests.
- `404` for missing or hidden objects.
- `409` for conflicts.
- `413` for an upload over the 50 MB limit, which `GET /api/upload/limits` reports.
- `422` for validation errors.
- `429` for rate limits.

`GET /health` returns `{"status": "healthy", "database": "connected"}` after a database
probe, or `503` with `"unhealthy"`. The app serves it at its root. Nginx does not route
to it. Ask the container (`docker/README.md`).

## Route families

### Upload and file data

`POST /api/upload`, `POST /api/upload/file-kind`, `GET /api/upload/limits`,
`GET /api/source-files/{source_file_id}/ambr-channels`,
`GET /api/source-files/{source_file_id}/assay-reader-keys` and `GET /api/data/normalized`:
`backend/docs/UPLOAD.md`.

### Ingestion

`GET /api/ingestions` lists workspace jobs with pagination, `since`, and repeatable
`status` filters. `GET /api/runs/{run_id}/ingestions` accepts repeatable `status` and
one worker `kind`, such as `reverse_remap`. `GET /api/ingestions/{job_id}` gives per-step
timings and counts, attempt and last-error fields. Use `POST /api/ingestions/{job_id}/retry`
to retry and `POST /api/ingestions/{data_source_id}/reprocess` to reprocess.

Reprocessing creates a new job and new raw, normalized and curated rows. It keeps the
earlier raw rows and preserves confirmed metric mappings. `POST /api/data-sources/{data_source_id}/channel-rules` pins a profiled
source to a newer approved revision of its source profile and reprocesses it under that
revision's channel rules (`docs/contracts/source-interpretation.md`). A missing retained source file is `404 {"code": "source_file_missing", ...}`.
Lease, retry and replay rules: `docs/contracts/scientific-response-jobs.md` and `docs/contracts/measurement-rw.md`.

### Runs

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/runs`, `/api/runs/facets`, `/api/runs/summary` | List with filters and pagination (`flagged=true` keeps runs with a `suspect` or `bad` measurement); facet counts; per-run quality counts, headline trend and metric columns for one page of runs |
| `POST` | `/api/runs/compare` | Sparse multi-run comparison, `docs/contracts/run-data.md` |
| `GET` | `/api/runs/{run_id}` | Detail |
| `PATCH` | `/api/runs/{run_id}` | Scientist; `name`, `description`, `status` (`draft`, `running`, `completed`; never `archived`); 200 receipt |
| `DELETE` | `/api/runs/{run_id}` | Admin; sets `status = archived`, optional `reason` for the audit row; 200 receipt |
| `GET` | `/api/runs/{run_id}/data` | `docs/contracts/run-data.md`; `max_points` 10–10000 (default 1000), `quality` list |
| `GET` | `/api/runs/{run_id}/flagged-points` | `docs/contracts/measurement-rw.md`; suspect and bad readings with rule or curation provenance |
| `GET` | `/api/runs/{run_id}/export` | Streamed ZIP, see below |
| `GET` | `/api/runs/{run_id}/acquisitions` | Recorded acquisitions of one run, metadata only; `source_kind`, `search`, `ids`, `limit` 1–200 (default 50), `offset` |
| `GET`/`POST` | `/api/runs/{run_id}/events` | Run events; `POST`: technician, `Idempotency-Key`, 201 receipt |
| `GET`/`POST`/`PUT` | `/api/runs/{run_id}/phases[/{phase_id}]` | Explicit process phases anchored by events, timestamps or relative time; never inferred; `POST` 201 / `PUT` 200 receipt: technician; `POST` needs `Idempotency-Key` |

Run writes return a command receipt. Its `result` names the object the command wrote and
the run's `data_revision` after the command. The response includes `Command-Receipt-ID`
and includes `Command-Replayed: true` on a replay. Read the changed run back through `GET`.

The list and facets omit archived runs unless the caller requests `status=archived`.
Detail, data, export and comparison still read archived runs. Restore one with
`PATCH {"status": "completed"}`. `PATCH` and `DELETE` write an `audit_logs` row only when
state changes.

`POST /api/runs/compare` takes `run_ids` (at most 12), optional `metrics`, `alignment`
(`relative` on `times`, `absolute` on `timestamps` with warnings for points that only
have relative time), `max_points_per_series`, `quality`, `event_anchor_kind`, `occurrence`, `phase_filter`,
`requested_unit` and `compatibility_mode`. It does not interpolate, convert units or
synthesize missing points.

Both comparison and run data use one detached series preparation service through adapters
(`docs/contracts/run-data.md`). Both retain their request and response shapes,
cache protocol and conflict codes.

`GET /api/runs/{run_id}/export` streams a ZIP with `manifest.json`, `run.json`,
`curation_actions.json`, `timeseries.csv` (full resolution), `assays.csv`, `events.csv`,
`phases.csv`, `sources/*`, and `audit.jsonl` for workspace admins. `include=` selects from
`timeseries,assays,metadata,events,phases,sources,audit`; an unknown or empty component is
`422`. The export lists anything a component cannot supply in `manifest.json` with a reason.
Every CSV cell passes through `app/services/csv_safety.py`, which prefixes a cell a
spreadsheet would evaluate as a formula.

### Experiments

The API supports experiment commands. The [experiment planning and analysis plan contract](../../docs/contracts/analysis-plan.md)
defines the design, binding, lifecycle and history rules. All reads are viewer-scoped and
private/no-store. Lists use `limit` 1–200, `offset`, `status` and literal `search`;
`run_count` excludes archived runs just as `GET /api/runs?experiment_id=` does.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/experiments`, `/{id}`, `/{id}/activity`, `/owners`, `/facets` | Viewer; scoped list, detail, history and discovery |
| `POST /api/experiments`, `PATCH /api/experiments/{id}` | Scientist; create needs `Idempotency-Key`, update experiment `If-Match` |
| `GET`/`PUT /api/experiments/{id}/factors`, `/{id}/design-units`, `/{id}/conditions` | Viewer / scientist; command uses a retained receipt and experiment `If-Match` |
| `POST /api/experiments/{id}/runs`, `/{id}/runs/{run_id}/unassign` | Scientist; explicit execution binding/unassignment under the planning command protocol |
| `POST /api/experiments/{id}/transitions` | Scientist for lifecycle actions; admin for archive/restore/legacy classification; planning command protocol |
| `GET`/`PUT /api/experiments/{id}/responses` | Viewer / scientist; write requires `Idempotency-Key` and experiment `If-Match` |
| `GET`/`PUT /api/experiments/{id}/analysis-plan` | Viewer / scientist; write requires `Idempotency-Key` and experiment `If-Match` |
| `POST /api/experiments/{id}/responses/recompute` | Scientist; `Idempotency-Key` and experiment `If-Match`; 202 reference-only receipt or whole-request refusal |
| `GET /api/experiments/{id}/response-jobs`, `GET /api/response-jobs/{id}` | Viewer; retained batch/job state |
| `POST /api/response-jobs/{id}/cancel` | Scientist; `If-Match: "response_job:<id>:<control_revision>"` |
| `POST /api/experiments/{id}/responses/preview` | Scientist; 200 `committed: false`, no `Idempotency-Key` or `If-Match` |

[Response jobs](../../docs/contracts/scientific-response-jobs.md) defines recompute,
preview, retry and preparation limits. Preview refusals include 413 for request/input/
payload limits, 429 admission limits, 503 runtime/busy, 504 deadline, 409 changed
plan/context and 403 revoked authority.

Response authoring and preview accept `event_span` with a `start` and an `end`
event selector in a scalar specification. The
[scientific method list](../../docs/contracts/scientific-specifications.md#scalar-methods)
also describes the separate balance evaluator, including `specific_rate:v1` and
`mean_specific_rate:v1`. Response jobs take scalar version 1 specifications.

`GET /api/experiments/{id}/effects` is a viewer read of the selected active responses.
The [analysis plan](../../docs/contracts/analysis-plan.md) sets `effects_model`, `factor_codings`,
`model_factor_ids` and one optional pair in `interaction_factor_ids` across responses.
A selection requires a reason. The Effects read returns the selected IDs alongside
all `factor_ids` needed for predictions. The plan read includes `effects_model_suggestion`
and `effects_factor_coding_suggestions`.
An explicit two-factor model the design cannot support returns `interaction_not_estimable`
for each response, with the interaction named in `refusal.factors`.

The API output carries the model version. For each response, it gives the fit, the
refusal, or the reason fermPlot withheld the result. For `responses_not_current`,
`not_current` lists each blocking run's `run_id`, `run_name`, `freshness`,
`freshness_reasons`, and `refresh_status` from the results matrix. The status can be null. The list is empty for other outcomes.

Fits report `model` and `test_level`. A saturated orthogonal two-level fit with at
least seven effects has kind `exploratory`. It reports Lenth's pseudo standard error
and both margins of error. It also reports half-normal plot coordinates and flags for
each effect.

Fits with residual degrees of freedom report `comparison_family`, `power`, and `screening`.
Main effects and single-pair fits include aliases in `omitted_interactions`.
Each inferential effect includes its interval, `adjustment`, `resolution_threshold`, and `detectable_effect`.

An optimizing response includes `best_levels`. A leading comparison gives its `priority`.
Cell means include their fitted unit count, with `run: false` when no fitted unit sits
at those levels. [Effects contract](../../docs/contracts/study-effects.md)

### Samples and assay results

`GET`/`POST /api/runs/{run_id}/samples`, `GET /api/samples/{sample_id}`,
`GET`/`POST /api/samples/{sample_id}/assay-results`, `GET /api/runs/{run_id}/assay-results`
(filter by sample, metric, quality). Assay results identify their metric by
`measurement_type_id`, `metric_code` and `measurement_type_version`. The API sets
`measurement_id` when fermPlot materializes a result in the curated `Measurement` read
surface. Sample phase is the string `phase_label`.

Both `POST` routes require a technician and `Idempotency-Key`. They return `201` with a
run command receipt. The receipt names the `sample` or `assay_result` and the run's
`data_revision`. Read the body back through `GET`. A duplicate sample code in the run is
`409 sample_code_exists` with the `sample_code`. A catalog change during an assay write
is `409 scientific_catalogue_changed` with `Retry-After: 1`.

### Metrics and units

| Method | Path | Notes |
| --- | --- | --- |
| `GET`/`POST` | `/api/metrics` | List with filters; create (the server generates the code) |
| `GET`/`PUT`/`DELETE` | `/api/metrics/{code}` | Detail with sub-metrics; update; soft-delete (inactive) |
| `GET` | `/api/metrics/{code}/history` | `MetricRevision` history |
| `POST` | `/api/metrics/{code}/review` | Mark reviewed |
| `GET`/`PUT` | `/api/metric-types/{id}/quality-rules` | Ingestion quality rules; `PUT` audits and writes a revision |
| `GET`, `GET`/`PUT` | `/api/units`, `/api/units/{unit_id}` | Units and conversion metadata |

`GET /api/metrics` accepts repeatable `quantity_kind` (any supplied kind matches) and
`species` (an exact catalog code). An unknown kind returns `422`. `total` counts all
filtered matches before pagination. `GET /api/metric-types/selected` includes each
selected metric's `quantity_kind` and `species` where set.

The API validates quality rule entries of the form `{rule, params, severity}` on write.

- `impossible` needs at least one bound.
- `spike.window` and `flatline.min_consecutive` are positive integers.
- `spike.threshold_sigma` is positive.
- `flatline.epsilon` and `warmup.duration_hours` are nonnegative.
- `range` takes no parameters.
- Unknown keys and nonfinite bounds return `422`.

An empty list keeps the default `range` rule. See `docs/contracts/metric-identity.md` for
identity and versioning rules.

### Metric mappings and curation

`GET /api/runs/{run_id}/metric-mappings`, `GET /api/data-sources/{id}/metric-mappings`,
`PATCH /api/metric-mappings/{id}` (choose an existing `MeasurementType.code` and `Unit`),
`POST /api/metric-mappings/{id}/confirm`. Both writes take a technician; the update
needs `Idempotency-Key` and returns `422` for unknown body fields. Confirmed mappings
survive reprocessing.

`PUT /api/data-sources/{id}/clock-alignment` with `{"kind": "run_zero"}` declares that
an elapsed-time-only source starts at the run's zero; `DELETE` withdraws it. Both take
a technician and `Idempotency-Key` (`docs/contracts/source-interpretation.md`).

`/api/curation/measurements/{mark-invalid,mark-suspect,restore-quality,deviation-note}`,
`/api/curation/measurements/edit-value`, `/api/curation/metric-mappings/{id}/remap`,
`/api/curation/data-sources/{id}/columns/remap-metric`,
`/api/curation/actions/{id}/reverse`, `GET /api/runs/{run_id}/curation-actions`, and
`GET /api/runs/{run_id}/curation-metrics` (the run's metrics with stored points). All
mutations take a scientist and `Idempotency-Key` and go through `CorrectionService`;
remaps update the mapping and reprocess the data source. Rules: `docs/contracts/measurement-rw.md`.

### Analysis

`GET /api/analysis-choices` lists the [global register](../../docs/contracts/analysis-plan.md#analysis-choices-register).
`GET /api/balance-methods` lists the [inputs for authoring balance responses](../../docs/contracts/scientific-specifications.md#multi-input-balance-specification-scientificspecv2).
`GET /api/analysis-runs` (filter by `run_id`) and `GET /api/analysis-runs/{id}` read
retained response executions. Each execution keeps its method version, spec, input
manifest, quality filter, warnings and scalar result. Run and result warnings carry
`{code, message, detail}`. Each `resolver_exclusion` warning on a `scientific_scalar`
result gives the `reason` and excluded `count` in `detail`.

### Activity

`GET /api/activity?limit=` (1–20, default 6) returns `{events: [{kind, count, latest_at,
earliest_at, run_id, label}]}`, newest first. `kind` is `runs` (runs created; archived runs
excluded) or `analyses` (analysis runs). The API groups rows of one kind into one event
when each row follows the previous one by at most five minutes. A bulk load is one event
with its full `count`. An event of one row carries its `run_id` and a `label` (the run
name or the analysis type).

### Settings, audit, docs

`GET /api/settings`, `GET`/`PUT /api/settings/{key}`, `GET /api/settings/timezone/default`.
`GET /api/audit-logs` (platform admin),
`GET /api/workspace-audit-logs` (workspace-scoped). `GET /api/docs/schema`,
`/api/docs/schema/tables`.

### Users and access requests

Platform admin only; no response carries `password_hash`.

| Method | Path | Notes |
| --- | --- | --- |
| `GET`/`POST` | `/api/users` | List with roles and memberships; create `{email, display_name, password, platform_roles}`, duplicate email `409 email_already_exists` |
| `PATCH` | `/api/users/{id}` | `display_name`, `is_active`, `password`; deactivating or setting a password revokes sessions |
| `POST` | `/api/users/{id}/invite` | Issue an invite link |
| `POST`/`DELETE` | `/api/users/{id}/memberships[/{workspace_id}]` | Grant or re-role `{workspace_id, role}`; revoke by deactivating the row (re-granting reuses it) |
| `GET` | `/api/access-requests` | Pending sign-up requests |
| `POST` | `/api/access-requests/{id}/approve`, `/decline` | Approve (creates the account and mails an invite) or decline |

Every write stages an `audit_logs` row in the same transaction. Use
`python -m app.db.bootstrap_admin` to add the first administrator on an empty database.
The command refuses to add an administrator to a database that already holds accounts
unless the operator passes `--force-add`. It never rewrites an existing password.

### Delegated credentials

[Delegated credentials](../../docs/contracts/delegated-credentials.md) owns the scope,
resource ceiling, lifetime, revocation and authority rules. The runtime route inventory
is `app/core/delegated_inventory.py`, which denies by default.

| Method | Path | Role and response |
| --- | --- | --- |
| `GET` | `/api/api-tokens` | Human session, any workspace role; own active-workspace metadata, page capped at 100 |
| `POST` | `/api/api-tokens` | Human scientist session; `Idempotency-Key`; 201 show-once secret |
| `POST` | `/api/api-tokens/{id}/revoke` | Human session, any workspace role; own credential; idempotent revocation |

Management requires the default-off `agent_access` capability. A disabled gate returns 404 `capability_unavailable` after authorization.
Present `Authorization: Bearer fp_…` (or `X-API-Key`) with `X-Workspace-ID`; a delegated
credential never falls back to a cookie. Unusable credentials return 401 `invalid_token`
with `WWW-Authenticate: Bearer`. Route/scope/resource refusals are distinct 403 codes;
objects outside a fixed-run grant are generic 404s.

Every delegated response and management refusal is private/no-store. Creation replay
returns `secret: null`, `secret_available: false` and `Command-Replayed: true`; recover
lost secret delivery by listing and revoking the unused credential and creating another.

### Local MCP adapter

`make mcp-serve` starts the local stdio adapter under one delegated credential; it
adds no HTTP route. The [adapter contract](../../docs/contracts/local-mcp.md) and
[generated guide](../../docs/contracts/mcp/agent-guide.md) define its eight tools,
refusals and receipt recovery.

### Prepared experiment matrix

`GET /api/experiments/{experiment_id}/matrix` is viewer-scoped and private/no-store.
It accepts bounded `run_ids`, `reference_run_ids`, `response_ids`, paging and optional
response-value sorting. It reads prepared results without evaluation or enqueuing.
Refusals include 409 `prepared_cohort_over_capacity`, 413 `prepared_payload_too_large`
and 503 `scientific_read_unavailable`. The [response jobs contract](../../docs/contracts/scientific-response-jobs.md)
owns selection, freshness, limits and retained-cell semantics.

### Response input choices

Viewer, private/no-store routes:

- `GET /api/experiments/{id}/response-input-runs` and its `/{run_id}/acquisitions`,
  `/events` and `/phases` children resolve recorded input metadata.
- `GET /api/metric-types/selected?ids=<uuid>` resolves saved metric identities,
  including inactive labels; unknown IDs return 404 `metric_not_found`.

The [response jobs contract](../../docs/contracts/scientific-response-jobs.md) defines
bounded explicit selection, paging, reference opt-in and metadata limits. These
reads establish neither scientific eligibility nor pilot approval.

### Descriptive experiment summary

`GET /api/experiments/{id}/summary` is a viewer, private/no-store prepared-result
read. It shares the matrix selectors and supports `factor_id` together with
`condition_kind=planned|recorded`; it performs no observation scan or computation.
The [response jobs contract](../../docs/contracts/scientific-response-jobs.md) owns
cohort denominators, exclusions, block statistics and ranks.

### Prepared completion evidence

`POST /api/experiments/{id}/transitions` with `action=complete` uses the planning
command protocol. `GET /api/experiments/{id}/completion-snapshots[/{snapshot_id}]`
is viewer-scoped and private/no-store; detail supports bounded `pin_limit` and
`pin_offset`. The [response jobs contract](../../docs/contracts/scientific-response-jobs.md)
defines the frozen manifest, incomplete-evidence acknowledgment and retained scalar
pins. Completing an experiment does not enqueue computation or publish a report.

### Typed scientific queries

| Routes | Role and response |
| --- | --- |
| `POST /api/scientific-queries` | Viewer; typed `series`, `responses` or `table` result; private/no-store |
| `POST /api/scientific-queries/estimate` | Viewer; discovery, limits and refusal estimate without extracting observations; private/no-store |

[Run data and scientific queries](../../docs/contracts/run-data.md#interactive-query-budgets-and-admission) owns the closed
schemas, shared preparation budgets and selection semantics. Hidden identities return
404; budget refusals return 422 `scientific_query_refused` (413 for request/payload
bytes), admission exhaustion 429, and snapshot exhaustion 503
`scientific_read_unavailable`. The estimate route takes no preparation slot.

### Immutable artifacts

[Artifacts](../../docs/contracts/artifacts.md) owns immutable definitions, payloads,
freshness and preparation. Responses are private/no-store; hidden objects return
404 and wrong-scope cursors 422 `invalid_cursor`.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/artifact-kinds` | Authenticated global code-owned schemas; no workspace context required |
| `POST /api/artifacts/preview` | Viewer; ephemeral preparation |
| `GET /api/artifacts[/{id}]`, `GET /api/artifacts/{id}/versions`, `GET /api/artifact-materializations/{id}` | Viewer; artifact detail ETag is `"artifact:<id>:<record_revision>"` |
| `POST /api/artifacts`, `/{id}/versions`, `/{id}/refresh`, `/{id}/archive` | Technician; artifacts capability; all but archive need `Idempotency-Key`, all but create `If-Match` |
| `GET /api/artifact-materialization-requests[/{id}]` | Viewer; durable async state |
| `POST /api/artifact-materialization-requests/{id}/cancel` | Technician; retained command receipt |

Create returns 201; async preparation returns 202. Command headers include
`Command-Receipt-ID` and `Command-Replayed: true` on replay. Missing/stale preconditions
return 428/412; changed input, mismatched idempotency key and busy commands return 409.
Commands require the default-off `artifacts` capability; reads and preview remain
available without it.

### Editable boards

[Artifacts and boards](../../docs/contracts/artifacts.md#editable-boards-and-narrative-citations) owns arrangement, current/pinned bindings,
whole-document replacement and citation rules. Responses are private/no-store;
hidden objects return generic 404 and invalid cursors 422.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/boards[/{id}]` | Viewer; detail ETag `"board:<id>:<record_revision>"` |
| `POST /api/boards` | Technician; artifacts capability, `Idempotency-Key`; 201 receipt |
| `PUT /api/boards/{id}`, `POST /api/boards/{id}/archive` | Technician; artifacts capability and board `If-Match` |

Citation validation returns 422; missing/stale preconditions return 428/412. Removing
a board item does not delete its retained evidence.

### Starter templates

[Artifacts and templates](../../docs/contracts/artifacts.md#code-owned-starter-templates) defines the code-owned templates, typed
bindings, atomic instantiation and shared aggregate budget.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/templates[/{key}]` | Authenticated global definitions |
| `POST /api/templates/{key}/preview` | Viewer; ephemeral item previews |
| `POST /api/templates/{key}/instantiate` | Technician; artifacts capability and `Idempotency-Key`; 201 board receipt with `Location` |

Responses are private/no-store. Hidden objects return generic 404; binding and budget
refusals return 422, moved inputs 409 `inputs_changed`, and whole-template deadline
exhaustion 503 `template_deadline_exceeded`. A receipt replay returns the original board.

### Report editions

The [report edition specification](../../docs/contracts/artifacts.md#immutable-report-editions) defines the
frozen manifest, reviewed pins, relationship to the live board, and how the edition
shows source status.

| Routes | Role and protocol |
| --- | --- |
| `POST /api/boards/{id}/publish` | Human scientist; reports capability, `Idempotency-Key`, board `If-Match`; 201 receipt |
| `GET /api/report-publications[/{id}]` | Viewer; immutable detail ETag `"report_publication:<id>:1"` |

Responses are private/no-store; receipts carry `Command-Receipt-ID`, `Location` and
`Command-Replayed: true` on replay.

- Publishing with a service principal or delegated credential returns 403
  `human_publisher_required`.
- Missing preconditions return 428. Stale preconditions return 412.
- Pin, freshness, coherence and input conflicts return 409.
- Publishing over budget returns 413.
- Hidden editions return generic 404.

Publishing requires the default-off `reports` capability. The contract's unresolved
layout and source-digest restrictions still apply.

### Prepared experiment exports

`GET /api/experiments/{id}/export` is viewer-scoped and private/no-store, with
`representation=design|matrix` and `format=json|csv`. Matrix export uses the matrix
selectors; `completion_snapshot_id` selects frozen evidence. An original unavailable
completion returns 409 `completion_responses_unavailable` for matrix export while
its design remains readable. The [response jobs contract](../../docs/contracts/scientific-response-jobs.md)
owns cohort, CSV, historical selection and payload limits.

## Example session

```bash
curl -X POST http://localhost:8100/api/upload -H "Authorization: Bearer <session-access-token>" \
  -F "file=@backend/sample-data/synthetic_data_01.csv"
export RUN_ID=<run_id from the response>
curl -H "Authorization: Bearer <session-access-token>" "http://localhost:8100/api/runs/$RUN_ID/data?series_representation=acquisition-v2"
```
