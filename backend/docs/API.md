# FermPlot API

REST API under `/api`. The generated OpenAPI UI (`/docs`, `/redoc` on the running server)
is the reference for request and response schemas; this document records the behaviour
the schema does not express: authentication, workspace scoping, rate limits, and the
per-family rules. For a route scan, `bash scripts/discover.sh api`.

Base URL: `http://localhost:8100` on the compose stack, `http://localhost:8000` under
native uvicorn. Examples below use 8100.

## Authentication

Every `/api/*` route requires an authenticated principal resolved by `require_auth`
(`backend/app/core/auth.py`) except `POST /api/auth/login`, `/logout`, `/refresh`,
`/request-access`, `/forgot-password`, `/password-reset`, `/accept-invite` and the two
`GET` token previews (`/api/auth/invite`, `/api/auth/password-reset`), which authenticate a
credential rather than requiring one. `GET /` and `GET /health` are public. The principal
(`backend/app/schemas/auth.py`, `Principal`) is a user or a service principal and is
recorded on every audited write.

`AUTH_MODE` selects the credential:

- `api_key`: `X-API-Key: <key>` or `Authorization: Bearer <key>`; resolves to a service
  principal. A missing key is `401 {"detail": "Missing API key"}`.
- `jwt`: the `fermplot_access` cookie, or `Authorization: Bearer <token>` for clients
  without cookies. A missing, expired, tampered, wrong-type or unknown-subject token is
  `401` with `WWW-Authenticate: Bearer`; a deactivated account is `401 Principal deactivated`.
  On a route whose authentication is optional an untrusted token degrades to the
  anonymous principal; a deactivated account is still refused.
- `disabled`: development only, with the `X-Dev-Persona` header selecting a seeded
  persona (`docs/workspace-demo-runbook.md`).

A credential beginning `fp_`, in either `Authorization: Bearer` or `X-API-Key`, selects
delegated authentication instead, whatever `AUTH_MODE` says and whatever ambient cookie
the request carries. See "Delegated credentials" below.

### Sessions

`POST /api/auth/login` verifies `{email, password}` and sets two `httpOnly`,
`SameSite=Lax` cookies (`Secure` whenever `ENV` is not `development`): `fermplot_access`
at `Path=/` with `JWT_ACCESS_TTL_SECONDS` (default 15 minutes) and `fermplot_refresh` at
`Path=/api/auth` with `JWT_REFRESH_TTL_SECONDS` (default 14 days). Every refusal is the
same `401 {"code": "invalid_credentials"}`, and the password check runs either way so
timing does not distinguish an unknown email from a wrong password. Outside `AUTH_MODE=jwt`,
`/login` and `/refresh` answer `503 {"code": "session_login_unavailable"}`; `/logout`
always works and returns `204`.

`POST /api/auth/refresh` rotates both tokens against the persisted `user_sessions` family:
only the family's current refresh token is accepted, and presenting a rotated-away token
revokes the whole family. Any refusal is `401 {"code": "invalid_refresh_token"}` and
clears both cookies. `/logout` clears the cookies and revokes the family its refresh cookie
names. Access tokens stay stateless for their TTL; to cut an account off at once,
`PATCH /api/users/{id}` with `is_active: false`, which principal resolution re-reads on
every request and which also revokes the account's sessions.

### Invites and password reset

Both hand the person a signed single-use link (`app/core/tokens.py`). The token carries a
fingerprint of the account's current password hash, so setting the password retires the
link and a replayed link is refused with `400`.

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
A request with no origin header is allowed; that is an API client with a Bearer token,
which carries no cookie a foreign site could use. `ALLOWED_ORIGINS` is also the CORS list.

### Workspaces

`X-Workspace-ID` is the only workspace selector; the server resolves context and a body
never chooses an owner. Malformed UUID `422`; several active memberships and no header
`409 workspace_context_required`; unknown, inactive, archived, quarantined, non-member or
hidden objects a generic `404`; insufficient role on a visible object
`403 workspace_permission_denied`. Roles: viewer < technician < scientist < admin. The
route classification is `docs/contracts/workspace-route-permissions.json`; the boundary
is `docs/contracts/workspace-ownership.md`.

## Rate limits

SlowAPI (`backend/app/core/rate_limit.py`), keyed on the client IP (first `X-Forwarded-For`
entry when present). Each default is overridable by its environment variable; exceeding
one returns `429` with `Retry-After: 60` and `{"detail": "Rate limit exceeded", "limit": ...}`.
The per-route mapping is the `@limiter.limit` decorator on each handler under
`backend/app/api/endpoints/`.

| Variable | Default | Applies to |
| --- | --- | --- |
| `RATE_LIMIT_UPLOAD` | `5/minute` | `POST /api/upload` |
| `RATE_LIMIT_DATA` | `100/minute` | Ordinary authenticated reads across access requests, activity, analysis, assays, audit, curation, data, docs, experiments, ingestions, mappings, metrics, runs, samples, settings, units, upload limits and users; also `POST /api/runs/compare` and the typed scientific queries |
| `RATE_LIMIT_WRITE` | `30/minute` | Access-request decisions; curation; ingestion retry/reprocess; mapping, metric, unit and settings writes; run, event and phase writes; sample and assay writes; user, invite and membership writes; `POST /api/docs/build` |
| `RATE_LIMIT_AUTH` | `60/minute` | `GET /api/auth/me`, invite and password-reset token previews; `POST /api/auth/logout`, `/refresh` |
| `RATE_LIMIT_LOGIN` | `10/minute` | `POST /api/auth/login`, `/accept-invite`, `/password-reset` |
| `RATE_LIMIT_ACCESS_REQUEST` | `5/minute` | `POST /api/auth/request-access` |
| `RATE_LIMIT_PASSWORD_RESET` | `5/minute` | `POST /api/auth/forgot-password` |
| `RATE_LIMIT_QUERY` | `20/minute` | `POST /api/analyze/{file_id}`, `/analysis-runs`, `/derived-metrics/recompute`, `/metrics/resolve` |
| `RATE_LIMIT_VERIFY` | `2/minute` | `GET /api/audit-logs/verify` |

## Errors

Errors are `{"detail": ...}`; where a client needs to branch, `detail` is an object with a
`code` (`workspace_context_required`, `invalid_credentials`, `source_file_missing`, ...).
Status codes: `400` invalid input, `401` unauthenticated, `403` forbidden, `404` not
found (also every hidden-object case), `409` conflict, `413` upload over the 50 MB
limit (`GET /api/upload/limits` reports it), `422` validation, `429` rate limit.

`GET /health` returns `{"status": "healthy", "database": "connected"}` after a database
probe, or `503` with `"unhealthy"`. It is mounted at the app root, so through nginx it is
not reachable; ask the container (`docker/README.md`).

## Route families

### Upload and file data

`POST /api/upload` (multipart `file`, optional `run_id`, `force_reprocess`, `timezone`)
validates the MIME type with libmagic (`_validate_mime_type`), stores the source file under
`UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`, one directory per data source, the
sanitised original filename inside), attaches to `run_id` or creates a run, and enqueues
an ingestion job. A checksum already attached to the target run short-circuits with
`is_duplicate: true` and the existing ids unless `force_reprocess=true`. Response model
`FileUploadResponse` (`backend/app/schemas/bioprocess.py`).

`GET /api/data/{file_id}` returns the file's variables as sparse `times`/`values` arrays
plus a `unified_time` array; `GET /api/data/normalized` queries normalized measurements
across runs with quality, validation flags and metric-version lineage. Neither has a
frontend client.

### Ingestion

`GET /api/ingestions` (workspace-wide, paginated, `since` and `status` filters),
`GET /api/runs/{run_id}/ingestions`, `GET /api/ingestions/{job_id}` (per-step timings and
counts, attempt and last-error fields), `POST /api/ingestions/{job_id}/retry`, and
`POST /api/ingestions/{data_source_id}/reprocess`. Reprocessing creates a new job and new
raw, normalized and curated rows, keeps the earlier raw rows, and preserves confirmed
metric mappings. A missing retained source file is `404 {"code": "source_file_missing", ...}`.
Lease, retry and replay rules: `docs/contracts/ingestion-worker.md`.

### Runs

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/runs`, `/api/runs/facets`, `/api/runs/summary` | List with filters and pagination; facet counts; per-run quality counts, headline trend and metric columns for one page of runs |
| `POST` | `/api/runs/compare` | Sparse multi-run comparison, `docs/contracts/run-comparison.md` |
| `GET` | `/api/runs/{run_id}` | Detail |
| `PATCH` | `/api/runs/{run_id}` | Scientist: `name`, `description`, `status` (`draft`, `running`, `completed`; never `archived`) |
| `DELETE` | `/api/runs/{run_id}` | Admin: sets `status = archived`, `204`, idempotent |
| `GET` | `/api/runs/{run_id}/data` | `docs/contracts/run-data.md`; `max_points` 10–10000 (default 1000), `quality` list |
| `GET` | `/api/runs/{run_id}/export` | Streamed ZIP, see below |
| `GET`/`POST` | `/api/runs/{run_id}/events` | Run events; `POST` writes an audit row |
| `GET`/`POST`/`PUT` | `/api/runs/{run_id}/phases[/{phase_id}]` | Explicit process phases anchored by events, timestamps or relative time; never inferred |

Archived runs are excluded from list and facets unless `status=archived` is requested,
and stay readable through detail, data, export and comparison; restore one with
`PATCH {"status": "completed"}`. `PATCH` and `DELETE` write an `audit_logs` row only when
state changes.

`POST /api/runs/compare` takes `run_ids` (at most 12), optional `metrics`, `alignment`
(`relative` on `time_hours`, `absolute` on `ts_utc` with warnings for points that only
have relative time), `max_points_per_series`, `quality`, `event_anchor`, `phase_filter`,
`requested_unit` and `compatibility_mode`. It does not interpolate, convert units or
synthesise missing points.

Both comparison and run data are adapters over one detached series preparation service
(`docs/contracts/scientific-queries.md`); their request and response shapes, cache
protocol and conflict codes are unchanged.

`GET /api/runs/{run_id}/export` streams a ZIP with `manifest.json`, `run.json`,
`curation_actions.json`, `timeseries.csv` (full resolution), `assays.csv`, `events.csv`,
`phases.csv`, `sources/*`, and `audit.jsonl` for workspace admins. `include=` selects from
`timeseries,assays,metadata,events,phases,sources,audit`; an unknown or empty component is
`422`; anything a component cannot supply is listed in `manifest.json` with a reason.
Every CSV cell passes through `app/services/csv_safety.py`, which prefixes a cell a
spreadsheet would evaluate as a formula.

### Experiments

`GET /api/experiments` (`limit` 1–200, `offset`, `status` `active`|`archived`, `search`)
and `GET /api/experiments/{id}`. `run_count` counts the runs `GET /api/runs?experiment_id=`
would list, so archived runs are excluded from both. Creating experiments and assigning
runs is not implemented (#185).

Responses and jobs (`docs/contracts/scientific-response-jobs.md`): `GET`/`PUT
/api/experiments/{id}/responses` (scientist, `Idempotency-Key`, experiment `If-Match`),
`POST /api/experiments/{id}/responses/recompute` (202 reference-only batch receipt or a
whole-request refusal), `GET /api/experiments/{id}/response-jobs`, `GET /api/response-jobs/{id}`
and `POST /api/response-jobs/{id}/cancel` (`If-Match: "response_job:<id>:<control_revision>"`).
New authoring and recompute require `FEATURE_RESPONSES_ENABLED`; cancellation does not.

Screening imports (`docs/contracts/screening-import.md`): `POST
/api/experiments/{id}/imports/preview` (technician, multipart `file` plus a `mapping` JSON
form field, refused for a service identity) retains the file once under the upload storage
reservation (`409 retained_capacity_exhausted` when the volume has no headroom, `415
screening_media_type_unsupported` for bytes libmagic does not read as text), reports the
first 100 problems with their full total and the culture plate map, and writes no
scientific row. Empty filenames, `.` and `..` are refused with
`422 screening_filename_invalid`; retained destinations must be regular files inside
that import's directory. An identity insertion race answers
`409 screening_import_identity_conflict`. A row whose original-cell JSON exceeds
65,536 bytes reports `original_cells_too_large` during preview. Result manifests allow
1,048,576 bytes, accommodating 500 rows even with worst-case escaped plate keys.
`POST /api/imports/{batch_id}/commit` (technician, `Idempotency-Key`, body naming the
mode, manifest digest and both expected experiment revisions) admits one all-or-nothing
publication and returns a 202 reference-only receipt. `GET /api/imports/{batch_id}` reads
durable batch state and its control ETag; `GET /api/imports/{batch_id}/result` returns the
immutable result manifest a published batch produced. All four require
`FEATURE_SCREENING_ENABLED`, which this build cannot enable. Authentication precedes
that capability check. Admission snapshots the committing credential and grants its own
three-attempt retry budget; re-preview refreshes the manifest digest. Publication checks
that credential again after writing science and before its final database-wall-time lease
fence. Published batch identity, results and item evidence are immutable in the database;
each item's source must belong to its batch and contain its acquisition. Published
sample/replicate identities are unique across screening batches. Candidate sample runs
are locked in UUID order before resolving targets and replaying replicate checks.

The existing `python -m app.workers` entry point runs `ScreeningImportWorker` alongside
ingestion with a separate session. Its claim/reaper loop idles while screening is off;
active publications renew their five-minute leases every minute through fenced,
independently committed updates. Reaping, refusal and publication take the batch lock
before changing the current attempt, so a superseded worker cannot alter a newer claim.

`POST /api/experiments/{id}/responses/preview` (scientist, `FEATURE_RESPONSES_ENABLED`)
evaluates one unsaved `ScientificSpecV1` against one explicitly selected run and saves
nothing. The body is `{run_id, spec}` within 64 KiB; there is no `Idempotency-Key` and no
`If-Match`, because a preview authors no command. The whole request is bounded at ten
seconds from admission, five seconds per statement, a 250 ms lock wait, 1,000,000 eligible
input rows and a 5 MiB payload; exceeding any of those is a structured refusal, never a
queued job. The 200 body is `committed: false` with the study's record and context
revisions, the effective spec digest, the trusted plan registration, input and context
digests, the whole detached snapshot context (catalogue identity, units, acquisition,
window, counts and the typed scalar outcome with its accounting) and the verified source
evidence. It never carries an execution, result, manifest, job or spec-version identity.
Refusals are `413 preview_request_too_large`/`preview_input_limit`/`preview_payload_too_large`,
`429` on the preparation admission limits, `503 preview_runtime_unavailable`/`preview_busy`,
`504 preview_deadline_exceeded`, `409 preview_plan_changed`/`preview_context_changed`/plan
coverage and `403 preview_authority_revoked`. Every response is `Cache-Control: private, no-store`.

### Samples and assay results

`GET`/`POST /api/runs/{run_id}/samples`, `GET /api/samples/{sample_id}`,
`GET`/`POST /api/samples/{sample_id}/assay-results`, `GET /api/runs/{run_id}/assay-results`
(filter by sample, metric, quality). Assay results identify their metric by
`measurement_type_id`, `metric_code` and `measurement_type_version`; `measurement_id` is
set when a result has been materialised into the curated `Measurement` surface. Sample
phase is the string `phase_label`.

### Metrics and units

| Method | Path | Notes |
| --- | --- | --- |
| `GET`/`POST` | `/api/metrics` | List with filters; create (the server generates the code) |
| `GET`/`PUT`/`DELETE` | `/api/metrics/{code}` | Detail with sub-metrics; update; soft-delete (inactive) |
| `GET` | `/api/metrics/{code}/history` | `MetricRevision` history |
| `POST` | `/api/metrics/{code}/review` | Mark reviewed |
| `POST` | `/api/metrics/resolve` | Resolve CSV column headers to metrics; the upload page calls it before uploading |
| `GET`/`PUT` | `/api/metric-types/{id}/quality-rules` | Ingestion quality rules; `PUT` audits and writes a revision |
| `GET`, `GET`/`PUT` | `/api/units`, `/api/units/{unit_id}` | Units and conversion metadata |

Quality-rule entries are `{rule, params, severity}` and are validated on write:
`impossible` needs at least one bound; `spike.window` and `flatline.min_consecutive` are
positive integers; `spike.threshold_sigma` is positive; `flatline.epsilon` and
`warmup.duration_hours` are non-negative; `range` takes no params; unknown keys and
non-finite bounds are `422`. An empty list keeps the default `range` rule. Identity and
versioning rules: `docs/contracts/metric-identity.md`.

### Metric mappings and curation

`GET /api/runs/{run_id}/metric-mappings`, `GET /api/data-sources/{id}/metric-mappings`,
`PATCH /api/metric-mappings/{id}` (choose an existing `MeasurementType.code` and `Unit`),
`POST /api/metric-mappings/{id}/confirm`. Confirmed mappings survive reprocessing.

`/api/curation/measurements/{mark-invalid,mark-suspect,restore-quality,deviation-note}`,
`/api/curation/measurements/{id}/edit-value`, `/api/curation/metric-mappings/{id}/remap`,
`/api/curation/data-sources/{id}/columns/remap-metric`,
`/api/curation/actions/{id}/reverse`, and `GET /api/runs/{run_id}/curation-actions`. All
mutations go through `CorrectionService`; remaps update the mapping and reprocess the
data source. Rules: `docs/contracts/measurement-rw.md`.

### Analysis

`POST /api/analysis-runs` (for a `run_id` or `file_id`), `GET /api/analysis-runs`
(filter by `file_id`, `run_id`), `GET /api/analysis-runs/{id}`,
`GET /api/runs/{run_id}/derived-metrics`, `POST /api/runs/{run_id}/derived-metrics/recompute`.
`POST /api/analyze/{file_id}` is the older wrapper and returns the same result plus
`analysis_run_id`.

An analysis run stores method version, parameters, input query and measurement ids,
quality filter (default excludes `bad`), selected variables, warnings and
scalar/series/window results. Run and result `warnings` are lists of
`{code, message, detail}` entries; a `scientific_scalar` result records one
`resolver_exclusion` entry per resolver reason that excluded selected records, with the
`reason` and `count` in `detail`. Derived metrics are append-only per run, keyed by result
type, source variable, method version and version; reads and recomputes default to
`good,suspect`, responses carry `requested_quality_filter` and each row
`computed_quality_filter`; rows written before quality filters were captured have a `NULL`
filter and never match a filtered read, so recompute the run to see them. Concurrent
recomputes serialise version allocation with an advisory lock. Each row's `unit` is
composed by the server from the parent run's `selected_variables` (growth rate `1/h`,
productivity product-unit per hour, yield product over substrate) and is `null` when
`value_numeric` is `null` or a role unit is missing; clients must not infer it. `stale:
true` means the lineage hash of the curated inputs no longer matches. Run data and
comparison never read derived metrics.

### Activity

`GET /api/activity?since=&until=` returns `{since, until, days: [{day, runs, ingestions}]}`,
one zero-filled row per UTC day, `since` defaulting to 14 days back and a window over 366
days `422`. Counts come from `GROUP BY` queries, not from a page of rows; archived runs are
excluded.

### Settings, audit, docs

`GET /api/settings`, `GET`/`PUT /api/settings/{key}`, `GET /api/settings/timezone/default`.
`GET /api/audit-logs` and `GET /api/audit-logs/verify` (platform admin; hash-chain check),
`GET /api/workspace-audit-logs` (workspace-scoped). `GET /api/docs/schema`,
`/api/docs/schema/tables`, `/api/docs/database[/{path}]` (built Sphinx HTML),
`POST /api/docs/build`.

### Users and access requests

Platform admin only, checked regardless of `WORKSPACE_ENFORCEMENT_ENABLED`; no response
carries `password_hash`.

| Method | Path | Notes |
| --- | --- | --- |
| `GET`/`POST` | `/api/users` | List with roles and memberships; create `{email, display_name, password, platform_roles}`, duplicate email `409 email_already_exists` |
| `PATCH` | `/api/users/{id}` | `display_name`, `is_active`, `password`; deactivating or setting a password revokes sessions |
| `POST` | `/api/users/{id}/invite` | Issue an invite link |
| `POST`/`DELETE` | `/api/users/{id}/memberships[/{workspace_id}]` | Grant or re-role `{workspace_id, role}`; revoke by deactivating the row (re-granting reuses it) |
| `GET` | `/api/access-requests` | Pending sign-up requests |
| `POST` | `/api/access-requests/{id}/approve`, `/decline` | Approve (creates the account and mails an invite) or decline |

Every write stages an `audit_logs` row in the same transaction. The first administrator on
an empty database comes from `python -m app.db.bootstrap_admin`, which refuses to add an
administrator to a database that already holds accounts unless `--force-add` is passed and
never rewrites an existing password.

### Delegated credentials

A delegated credential lets a narrow external client act for one human in one workspace
under a ceiling fixed at issue time. `docs/contracts/delegated-credentials.md` is the
locked contract; `app/core/delegated_policy.py` holds the runtime route inventory.

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/api-tokens` | The caller's own credentials in the active workspace, metadata only; a bounded page of 100, live credentials first |
| `POST` | `/api/api-tokens` | `{name, scopes, role_ceiling, resource_mode, run_ids?, expires_in_days?}`; requires `Idempotency-Key`; `201` returns the secret once |
| `POST` | `/api/api-tokens/{id}/revoke` | Idempotent; applies to every delegated path at once |

All three sit behind the default-off `agent_access` capability
(`FEATURE_AGENT_ACCESS_ENABLED`): after authorization, a disabled capability answers
`404 {"code": "capability_unavailable", "capability": "agent_access"}`, listing included,
because a deployment that has not accepted agent access holds nothing to list. All three
require a human session holding at least the `scientist` role, and all three are denied to
delegated credentials, which therefore cannot mint, list or revoke anything. A viewer or
technician is `403 workspace_permission_denied`; a service key, a delegated credential and
the development persona are `403 human_session_required`. `artifacts:draft`
requires at least a technician ceiling, and `scientist` is the highest ceiling any
credential may carry. A holder keeps at most 20 active credentials per workspace, each
living at most 90 days (30 by default).

Creation is the show-once exception to receipt replay: the receipt references the
credential row and never the secret, so replaying the key answers `secret: null` and
`secret_available: false` with `Command-Replayed: true`. A lost create response is
recovered by listing and revoking the unused credential and minting another.

Presenting a credential: `Authorization: Bearer fp_…` (or `X-API-Key`) plus
`X-Workspace-ID`, which stays the sole workspace selector. One refusal,
`401 {"code": "invalid_token"}` with `WWW-Authenticate: Bearer`, covers every unusable
credential: unknown, malformed, expired, revoked, inactive, two credential headers that
differ, a credential presented on `/docs`, `/openapi.json`, `/redoc` or any path the API
inventory does not classify, and any credential, live or not, presented while
`agent_access` is off — refused before the credential table is read, so it leaves no
last-use mark. There is no fallback to a cookie, a legacy key or the
anonymous principal. Authentication happens at the edge before the body is decoded, so an
unusable credential never receives a validation error quoting its own request. With
`WORKSPACE_ENFORCEMENT_ENABLED` off a presented credential is
`503 delegated_access_unavailable`, and so is a credential-management request.

Every operation is default-denied. `GET /api/capabilities` projects the effective ceiling
under `delegated`, including the exact operations the credential reaches. The refusals are
distinct: `403 delegated_route_denied` for an operation outside the inventory,
`403 delegated_scope_denied` for a missing scope, `403 delegated_resource_denied` for a
resource mode the operation does not accept, and `403 delegated_deferred_preparation_denied`
for `preparation: "async"`, which a queued command cannot reauthorize because nothing it
stores names the credential. A run outside a fixed-run grant is hidden as the ordinary
`404`, and a malformed credential request is `422 invalid_credential_request`. Every
delegated response carries `Cache-Control: private, no-store`, as does every refusal of a
credential-management request. Rate budgets key on the human, so extra credentials add no
capacity.

### Local MCP adapter

`make mcp-serve` (`python -m app.mcp`) is a local stdio MCP server that wraps eight of
the routes above for an agent runtime on the scientist's machine, under one delegated
`fp_` credential from the environment. It adds no route and no calculation; the routes
it may issue, the tool schemas and the refusal shape are locked in
`docs/contracts/local-mcp.md`, with the generated guide and schemas in `docs/contracts/mcp/`.

## Example session

```bash
curl -X POST http://localhost:8100/api/upload -H "X-API-Key: <key>" \
  -F "file=@backend/sample-data/synthetic_data_01.csv"
export FILE_ID=<file_id from the response>
curl -H "X-API-Key: <key>" "http://localhost:8100/api/data/$FILE_ID"
curl -X POST -H "X-API-Key: <key>" "http://localhost:8100/api/analyze/$FILE_ID"
```

### Prepared study matrix

`GET /api/experiments/{experiment_id}/matrix` is viewer-scoped and private/no-store.
The generated `PreparedStudy` schema describes current response/spec selection,
complete cohort/group totals, ordered run IDs, current planned/recorded context and
retained cells with independent scalar outcome, freshness and latest-job state.
Repeated `response_ids` selects up to 12 columns (default first four); repeated
`reference_run_ids` explicitly includes up to 12 labeled references. Optional repeated
`run_ids` selects an ordered subset. Pages use `limit=50` (max 200) and `offset=0`.
`sort_response_id` names a selected column; `direction=asc|desc` uses only current
finite values, nulls last, with stable UUID ties.

No observation scan or computation occurs on a cache miss. Above 500 selected home
runs, UUID pages remain readable with explicit incomplete/over-capacity flags;
complete cohort operations and value sorting return `409 prepared_cohort_over_capacity`.
Payloads above 5 MiB return `413 prepared_payload_too_large`; snapshot budget exhaustion
returns `503 scientific_read_unavailable`.

### Response input choices

`GET /api/experiments/{experiment_id}/response-input-runs` lists current home metadata;
`include_references=true` adds current labeled references, and `include_archived=true`
shows archived state. Its `/{run_id}/acquisitions`, `/events`, and `/phases` child routes
return recorded metadata only. Reference children require `as_reference=true`.
Acquisitions optionally filter `source_kind=timeseries|assay` and declared-label
`search`; run `search` matches names. Temporal pages optionally filter exact
`event_type` or `phase_type`. These choices do not assert scientific eligibility.

All four routes use `limit=50` (max 200), `offset=0`, and optional repeated `ids` (max
200). Explicit IDs require offset zero and resolve in supplied order or fail as a
whole. `total` counts the complete filtered scope even during explicit resolution;
`selection_mode` distinguishes a page from an explicit selection. The closed page
schemas include consumed study/run revisions. Metadata bytes are checked before
hydration against a 256 KiB ceiling; excessive payloads return
`413 response_input_metadata_too_large`. All success/error responses are private/no-store.

`GET /api/metric-types/selected?ids=<uuid>` resolves up to 12 ordered saved metric UUIDs,
including inactive or unreviewed labels, and returns catalogue epoch. Unknown IDs
return `404 metric_not_found`; duplicates or excessive IDs return 422. This does not
claim pilot approval and preserves the existing `/api/metrics/{code}` route.



### Descriptive study summary

`GET /api/experiments/{experiment_id}/summary` uses the matrix's bounded `run_ids`,
`reference_run_ids` and `response_ids` selection. `limit` (50, maximum 200) and `offset`
page eligible members only; all denominators, block statistics and ranks use the
complete selected cohort. Current finite treatment/control home results are eligible;
references, archive state, unplanned/blank/unclassified roles, freshness and non-value
outcomes have disjoint exclusion counts. Declared blocks and unblocked are separate.

`factor_id` and `condition_kind=planned|recorded` must be supplied together for exact
factor-value groups; missing recorded values remain missing. The closed response
includes context identities, run/replicate declarations, retained execution identities,
block/role statistics, optional dense objective ranks and inclusive range counts.
This viewer read is private/no-store, takes one bounded scientific snapshot and does
not read observations, publish evidence or queue computation.

### Prepared completion evidence

`POST /api/experiments/{experiment_id}/transitions` with `action=complete` retains the
whole supported home/current-reference cohort and all active responses, independently
of a displayed matrix page or the default four columns. It requires an active study,
a nonblank conclusion and a nonarchived home execution. Any incomplete selected cell,
no definitions, or unexecuted planned units requires `acknowledge_incomplete=true` and
`reason`; complete current values do not. No scientific evaluation or implicit job
submission occurs.

`GET /api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}` returns the
retained context and a closed versioned `response_manifest`: version 1 remains
`responses_unavailable` with an empty response list; version 2 is `prepared`, containing
`matrix`, `acknowledge_incomplete` and `incomplete_reasons`. Codes are
`no_response_definitions`, `unexecuted_units`, `uncomputed_response`,
`unavailable_response`, `stale_response` and `non_value_response`.
Its `scalar_pins` page includes the exact response, run, spec-version, execution, result
and input-manifest IDs, with `pin_limit` default 50/maximum 200 and `pin_offset` default
zero. Lists remain metadata-only; all reads remain viewer-scoped and private/no-store.

### Typed scientific queries

`POST /api/scientific-queries` and `POST /api/scientific-queries/estimate` are
viewer-scoped and private/no-store; `docs/contracts/scientific-queries.md` locks them.
The body is discriminated by `kind`.

`kind=series` takes ordered `run_ids` (at most 12), optional ordered `metric_ids`
(catalogue UUIDs, at most 8), optional `acquisition_ids`, `alignment`, `event_anchor`,
`phase_filter`, `start_hours`/`end_hours`, `quality`, `point_budget` (4–2,000, default
1,000) and `include_events`/`include_phases`. It returns full series descriptors, the
ordered consumed revisions, the per-run coordinate view, the catalogue fingerprint and
epoch, sparse equal-length times/timestamps/values/qualities/gap markers, per-series original, retained and excluded
counts, missing-series reasons, selection diagnostics and the reduction algorithm and
version actually used. All discovered acquisitions count against the 48-series ceiling,
including ones a quality filter or an eligibility reason excluded.

`kind=responses` and `kind=table` take an `experiment_id`, optional `response_ids`,
`run_ids` and `reference_run_ids`, and `limit`/`offset`; `table` also takes
`sort_response_id` and `direction`. Both read prepared results only: no observation scan,
no evaluation and no queued work. `responses` returns retained cells without planned
design context; `table` returns the approved matrix page. Any cell that is not `current`
adds one `recompute` command naming
`POST /api/experiments/{id}/responses/recompute`, its required scientist role and the
exact runs and active spec versions that would refresh it.

`/estimate` resolves the same visibility, then reports the effective limits, the bounded
discovery counts and every refusal the query would raise, without extracting an
observation. Hidden or mixed-workspace IDs are a generic `404 {"code": "not_found"}` on
both routes; an unknown metric UUID is `404 metric_not_found`. Exceeding a ceiling refuses
the whole operation with `422` — `413` for the 64 KiB request and 5 MiB payload ceilings —
and `{"code": "scientific_query_refused", "refusals": [{"limit", "requested", "allowed"}]}`.
Snapshot budget exhaustion is `503 scientific_read_unavailable`.

`POST /api/scientific-queries` holds one slot from the shared interactive preparation
counters (60/principal/minute, 300/workspace/minute, 2 concurrent per principal, 8 per
workspace) that every interactive preparation shares; exhausting one is `429` with the
admission's `preparation_rate_exceeded` or `preparation_concurrency_exceeded` detail. The
slot is taken before the read snapshot opens and released after the query ends, however it
ended. `/estimate` takes no slot.

### Immutable artifacts

`docs/contracts/artifacts.md` locks the artifact graph, the four kinds, the canonical
JSON profile, freshness and the commands. Every response is private/no-store, lists
default to 25 and cap at 100 behind a stable scoped cursor, and a hidden, foreign or
absent identity is a generic `404 {"code": "not_found"}`.

`GET /api/artifact-kinds` is authenticated and returns the code-owned spec and payload
JSON Schemas for `timeseries:v1`, `response_table:v1`, `kpi:v1` and `markdown:v1`, with
the renderer profile and whether the kind supports asynchronous preparation.

`POST /api/artifacts/preview` is viewer-scoped, takes one slot from the shared
interactive preparation counters, and returns the payload, its byte length, its
definition and input-vector hashes and its warnings. It creates no artifact, version,
materialization or domain row.

`GET /api/artifacts`, `GET /api/artifacts/{artifact_id}`,
`GET /api/artifacts/{artifact_id}/versions` and
`GET /api/artifact-materializations/{materialization_id}` are viewer-scoped reads. The
listing takes `state`, `kind` and `freshness` filters and pages them server-side:
`state` and `kind` narrow the query, `freshness` narrows on the computed data state by
examining a bounded number of artifacts per request and answering with the cursor to
continue from. A cursor belongs to the exact selection that minted it and any other
selection refuses it with `422 invalid_cursor`. The
artifact detail carries an `ETag` of `"artifact:<id>:<record_revision>"`, which the
commands require as `If-Match`. Every read of saved evidence reports three independent
axes: `data_state` (`fresh`/`stale`/`unavailable`), `definition_state`
(`current`/`older_version`) and `render_state` (`supported`/`unsupported`), with reasons
only after the complete dependency chain is authorized.

`POST /api/artifacts` (201), `POST /api/artifacts/{id}/versions`,
`POST /api/artifacts/{id}/refresh` and `POST /api/artifacts/{id}/archive` are
technician-scoped commands behind the default-off `artifacts` capability. They require
`Idempotency-Key`, and every one except create requires `If-Match`. Preparation happens
before the command, outside every publication lock; the command re-fences the frozen
input vector and answers `409 {"code": "inputs_changed"}` without publishing anything if
a pinned run, study, response spec or the catalogue epoch moved. Missing preconditions
are `428 precondition_required` and stale ones `412 precondition_failed`; a repeated key
with a different body is `409 idempotency_key_mismatch`; lock or statement timeouts are
`409 command_busy`. Responses are reference-only receipts carrying `Command-Receipt-ID`
and, on replay, `Command-Replayed: true`.

`preparation: "async"` records a durable request instead of preparing inline and answers
202. `GET /api/artifact-materialization-requests[/{id}]` rediscovers those requests and
`POST /api/artifact-materialization-requests/{id}/cancel` cancels one. A completion can
only publish to the exact version the request named, and never over a newer head. A second
live request for the same version is `409 artifact_materialization_in_flight`. A claimed
attempt occupies one slot of the same shared interactive preparation pool the queries and
previews use, so a principal at its allowance leaves its requests queued and its next
query is `429`.

### Editable boards

`docs/contracts/boards.md` locks the board graph, the item bindings and the citation
pins. A board holds arrangement, never evidence. Every response is private/no-store,
lists default to 25 and cap at 100 behind a stable scoped cursor, and a hidden, foreign
or absent identity is a generic `404 {"code": "not_found"}`.

`GET /api/boards` and `GET /api/boards/{board_id}` are viewer-scoped reads. The detail
carries an `ETag` of `"board:<id>:<record_revision>"`, the ordered items with the exact
materialization each one shows, that evidence's three freshness axes, and every citation
with `state` of `current` or `older`.

`POST /api/boards` (201), `PUT /api/boards/{board_id}` and
`POST /api/boards/{board_id}/archive` are technician-scoped commands behind the
default-off `artifacts` capability. They require `Idempotency-Key`; `PUT` and archive also
require `If-Match`. `PUT` submits the whole document: an item's position is its ordinal in
the submitted list, and an item keeping its key and artifact keeps its identity, placement
time and template provenance. Removing an item removes one board row and never its
artifact, versions, evidence or dependency edges.

An item binds `current` (it shows the artifact head) or `pinned` (it shows one
materialization of that artifact's own version, for good). A narrative item's citations
must name same-board evidence keys and exactly the materializations frozen into that
narrative's own saved payload; anything else is
`422 board_citation_mismatch`, `board_citation_evidence_unknown`,
`board_citation_not_evidence` or `board_citations_not_narrative`. Refreshing a chart moves
what its item shows and leaves the citation where it was, reported as `older` until the
author publishes a new narrative version and submits the matching pins.

### Starter templates

`docs/contracts/boards.md` locks the three code-owned templates, their typed slots and
their aggregate budget. `GET /api/templates` and `GET /api/templates/{key}` are
authenticated reads of code-owned definitions: a key, a version, a hash over the
canonical definition, the typed slots and the items the template generates. They carry no
workspace row and no concrete identity.

`POST /api/templates/{key}/preview` is viewer-scoped, takes one slot from the shared
interactive preparation counters, and returns one entry per generated item with its
payload, byte length, hashes and warnings. A narrative entry has no payload and no
definition hash because its citations resolve only at instantiation; it reports the
sibling item keys it will cite. Preview creates no artifact, board or domain row.

`POST /api/templates/{key}/instantiate` (201) is technician-scoped, requires
`Idempotency-Key`, and is all-or-nothing: it publishes every artifact, definition,
materialization, board, item, citation, receipt and audit row in one transaction or none
of them, and answers `409 inputs_changed` without publishing anything when a pinned input
moved between preparation and the command. The receipt names the board, and `Location`
points at it. A repeated key yields one board.

Both routes charge one aggregate budget across every item — retained points, discovered
series and payload bytes summed over the whole template against the ceilings one
interactive query gets — and refuse the whole operation with
`422 template_budget_exceeded`. Every series item is projected against what the items
before it leave before any item is prepared, and the whole template shares one wall-clock
deadline; spending it is `503 template_deadline_exceeded`. Instantiate resolves the
capability gate and its retained receipt before preparing, so a replayed key returns the
original receipt without reading anything.
Incomplete or undeclared bindings are
`422 template_binding_incomplete` / `template_slot_unknown`, and a binding naming a
hidden or absent object is a generic `404`.
### Report publications

`docs/contracts/report-publication.md` locks the frozen edition, its manifest, the
publish command and the Reports reads. Every response is private/no-store, lists
default to 25 and cap at 100 behind a stable scoped cursor, and a hidden, foreign or
absent edition is a generic `404 {"code": "not_found"}`.

`POST /api/boards/{board_id}/publish` (201) is a scientist command behind the
default-off `reports` capability, and only a human's own session may run it: a service
principal or any delegated credential is `403 human_publisher_required` whatever its
role. It requires `Idempotency-Key` and `If-Match: "board:<board_id>:<revision>"`
(`428 precondition_required` when absent, `412 precondition_failed` when it names
another board or a stale revision, with the current revision and ETag). The body carries `title`, one to twenty-four item pins — stable
`item_key`, exact `artifact_id`, `version_id`, `materialization_id`, optional caption,
layout and, for a narrative, the reviewed `citations` — and `acknowledgements` in which
`narrative`, `sources_and_quality`, `warnings` and `pins` are each `true`. Nothing is
prepared or refreshed. The board must be active and in document mode. Its locked
revision supplies the title, item order, captions and citations; request pins must
match all board bindings. Request layout remains in use pending the layout contract
reconciliation recorded in the publication contract. The command refuses:
`409 publication_pin_mismatch`, `publication_artifact_archived`,
`publication_definition_not_current`, `publication_item_unsupported`,
`publication_item_empty`, `publication_citation_unresolved`,
`publication_items_incoherent`, `publication_inputs_changed` (a pinned run, study,
response spec or the catalogue moved between review and the fence, with `reasons`),
`413 publication_too_large` naming the exceeded budget (24 chart panels, 96,000
retained points, 16 MiB of frozen payload). The response is a reference-only receipt
with `Command-Receipt-ID`, `Location` and, on replay, `Command-Replayed: true`.

`GET /api/report-publications` (`board_id`, `limit`, `cursor`) and
`GET /api/report-publications/{publication_id}` are viewer reads. The detail returns the
stored `PublicationManifest` exactly as frozen — ordered items with their payloads and
digests, shared cohort/context/condition/spec/source evidence, counts, warnings,
acknowledgements, authors, publisher and renderer profile — and carries an `ETag` of
`"report_publication:<id>:1"`. Both reads report a separate `source_status`
(`source_state` `current`/`newer`/`unavailable` with reasons, `definition_state` and
`evidence_state` `current`/`newer`) from bounded current-identity lookups; it never
redraws the edition.

### Prepared study exports

The existing `GET /api/experiments/{experiment_id}/export` defaults to
`representation=design`. `representation=matrix` uses the matrix route's exact
`run_ids`, `reference_run_ids`, `response_ids`, paging and value-sort selection,
with `format=json|csv`. Design-unit selectors cannot be mixed with matrix selectors.
JSON contains the prepared matrix and its current or immutable completion source.
CSV starts with one selection row containing complete selected-cohort identities,
totals, response definitions and immutable specifications, then one row per selected
run/response cell. Empty response sets retain actual run rows. Numeric cells remain
numeric; authored text uses the shared formula-safe writer. Both formats are bounded
by the existing 16 MiB study-export ceiling.

With `completion_snapshot_id`, matrix exports select only the stored complete
prepared projection. Later study moves, labels, specifications, catalogue changes
and recomputations cannot relabel its context, outcomes, units or evidence identities.
Historical selections opt into frozen references explicitly and preserve complete
selection totals before paging. Original unavailable milestones return
`409 completion_responses_unavailable` for matrix export; their design exports remain
available. These reads do not evaluate observations or create scientific jobs.


## Report exports

`POST /api/report-publications/{publication_id}/exports` accepts a human technician's
`Idempotency-Key` command with `If-Match: "report_publication:<publication_id>:1"`
and `{"format":"html","renderer_profile":"publication-v1"}`
(or `pdf`) and returns a reference-only 202 receipt. A fresh compatible export worker
heartbeat is required; otherwise it returns 503 `export_unavailable` with
`Retry-After: 30`. Missing `If-Match` returns 428 `precondition_required`; any other
ETag returns 412 `precondition_failed`. The precondition participates in receipt identity,
so a changed precondition under a committed key returns 409 `idempotency_key_mismatch`.
Authorization precedes precondition checks. Service and delegated identities cannot enqueue.

`GET /api/report-exports/{export_id}` returns viewer-authorized durable status and output
metadata. `GET /api/report-exports/{export_id}/content` separately authorizes the viewer
and publication, then serves the immutable stored bytes as an attachment. Before success
it returns 409 `export_not_ready`. Repeated downloads return identical bytes, filename,
length and checksum. Every route uses the request workspace and private/no-store; hidden
objects return generic 404.

The export worker reads and validates the immutable publication manifest in the request
workspace. Retained dependency ownership follows the publication and artifact composite
foreign keys; later source archival or revisions do not change or refuse the frozen
edition. It renders the frozen manifest, never live app pages. See
[the report export contract](../../docs/contracts/report-export.md) for limits, immutable
BYTEA storage and process isolation.
