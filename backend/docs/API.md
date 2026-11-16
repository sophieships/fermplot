# FermPlot API

REST API under `/api`. The generated OpenAPI UI (`/docs`, `/redoc` on the running server)
is the reference for request and response schemas; this document records the behaviour
the schema does not express: authentication, workspace scoping, rate limits, and the
per-family rules.

Base URL: `http://localhost:8100` on the compose stack, `http://localhost:8000` under
native uvicorn. Examples below use 8100.

## Authentication

Every `/api/*` route requires an authenticated principal resolved by `require_auth`
(`backend/app/core/auth.py`) except `POST /api/auth/login`, `/logout`, `/refresh`,
`/request-access`, `/forgot-password`, `/password-reset`, `/accept-invite`, `/demo`, the two
`GET` token previews (`/api/auth/invite`, `/api/auth/password-reset`) and `GET /api/auth/demo`,
which authenticate a credential, or start the demo session, rather than requiring one. `GET /` and `GET /health` are public. The principal
(`backend/app/schemas/auth.py`, `Principal`) is a user or a service principal and is
recorded on every audited write.

`AUTH_MODE` selects the credential:

- `api_key`: `X-API-Key: <key>` or `Authorization: Bearer <key>`; resolves to a service
  principal. A missing key is `401 {"detail": "Missing API key"}`.
- `jwt`: the `fermplot_access` cookie, or `Authorization: Bearer <token>` for clients
  without cookies. A missing, expired, tampered, wrong-type or unknown-subject token is
  `401` with `WWW-Authenticate: Bearer`; a deactivated account is `401 Principal deactivated`.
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
names. Every request re-reads the family its access token names: once that family is
revoked, past its refresh window or older than `JWT_SESSION_TTL_SECONDS` (default 30 days,
counted from sign-in), the token gets the `401` an expired one gets and refresh is refused.

### Demo session

`DEMO_USER_EMAIL` names a read-only demo account. `POST /api/auth/demo` starts an ordinary
session for it, with the same cookies as `/login` and no credentials. It answers `404`
when `DEMO_USER_EMAIL` is unset, and `503 {"code": "demo_unavailable"}` with no cookies
unless the account is active, has no password and no platform role, and has exactly one
active membership, `viewer`, in an active workspace. It answers
`409 {"code": "signed_in"}` with no cookies when the request carries a live session of
another account. `GET /api/auth/demo` answers `{"available": bool}` from the same check.
The principal carries `demo: true` and `email: null`. A demo session cannot be refreshed
once it is older than `DEMO_SESSION_HOURS` (default 4) or once the account fails the
check above, which also revokes its sessions; its rate budget is keyed by principal and
client address, and `/forgot-password` never mails the demo address.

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
| `RATE_LIMIT_WRITE` | `30/minute` | Access-request decisions; curation; ingestion retry/reprocess; mapping, metric, unit and settings writes; run, event and phase writes; sample and assay writes; user, invite and membership writes |
| `RATE_LIMIT_AUTH` | `60/minute` | `GET /api/auth/me`, `/demo`, invite and password-reset token previews; `POST /api/auth/logout`, `/refresh` |
| `RATE_LIMIT_LOGIN` | `10/minute` | `POST /api/auth/login`, `/demo`, `/accept-invite`, `/password-reset` |
| `RATE_LIMIT_ACCESS_REQUEST` | `5/minute` | `POST /api/auth/request-access` |
| `RATE_LIMIT_PASSWORD_RESET` | `5/minute` | `POST /api/auth/forgot-password` |
| `RATE_LIMIT_QUERY` | `20/minute` | `/derived-metrics/recompute`, `/metrics/resolve` |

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

`POST /api/upload` (multipart `file`, optional `run_id`, `force_reprocess`, `timezone`,
`file_kind`, `ambr_options`, `layout_profile`, `assay_reader`) checks the file type, stores the source file under
`UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`, one directory per data source, the
sanitised original filename inside), attaches to `run_id` or creates a run, and enqueues
an ingestion job, as one scoped command with a receipt (`uploads.create`). It requires
`Idempotency-Key`; a repeat answers `Command-Replayed: true` with the same body, rebuilt
from the rows its receipt names, and the same key with another file or field is
`409 idempotency_key_mismatch`. A checksum
already attached to the target run short-circuits with `is_duplicate: true` and the
existing ids unless `force_reprocess=true`. An upload that cannot lock its run in time
answers `409 command_busy` with `Retry-After: 1`. Response model
`FileUploadResponse` (`backend/app/schemas/bioprocess.py`). `file_kind` (`timeseries`, the
default, `assay` or `ambr250_station`) picks the parser. A `timeseries` or `assay` upload
is a `.csv` file whose MIME type libmagic reports as CSV or plain text
(`validate_mime_type`); any other type is `415`.

`file_kind=ambr250_station` imports one ambr250 station from a `.zip` built by
`scripts/pack_ambr_station.py`: `VariableIdentifiers.txt`, `ambr250 Experiment.txt` and the
station's `*.all.csv` history members. The route checks the ZIP structure (the local-header
signature and a readable central directory, `validate_zip_upload`) instead of libmagic and
answers `415` when it is not a ZIP. `timezone` is required and names the IANA zone of the
station's naive clock; without it the upload is `422 ambr_timezone_required`, and a name
that is not an IANA zone is `422 ambr_timezone_invalid`. The optional `ambr_options` form
field is a JSON object of at most 64 KiB:

```json
{"channels": ["pH (pH)", "Temperature (°C)"],
 "interval": {"start": "REDACTED", "end": "REDACTED"}}
```

`channels` lists the VariableKeys to import; without it the import takes the channels of
`CORE_CHANNELS` (`backend/app/core/ambr/options.py`) that are present and importable.
`interval` is half-open, `[start, end)`: a row is kept when `start <= time < end`, with
both bounds naive ISO-8601 times in the declared clock (up to seven fractional digits) and
`start` before `end`. An unknown key at either level, a wrong type or invalid JSON is
`422 ambr_options_invalid`, and so is `ambr_options` sent with another `file_kind`.

The route opens the ZIP and plans the import before it creates a data source, so a refused
package or option set creates none and answers `422` with a `detail` object holding `code`
(an `ambr_*` code), `message` and context fields that name what was refused, for example
`member` or `basename` for a ZIP member, `refused_channels` (`[{"variable_key", "code"}]`,
such as `ambr_channel_setpoint`) for requested channels, `duplicates` for a repeated
channel, and `start` and `end` for an interval. The codes are raised in `backend/app/core/ambr/`. A
refusal found while reading rows, such as `ambr_value_invalid`, fails the ingestion job
permanently with that code as its `error_code`. The same ZIP with the same options on the
same run is a duplicate (`is_duplicate: true`); the same ZIP with different options is
`409 source_interpretation_conflict`.

A `timeseries` upload with a `layout_profile` form field, a grammar 1 profile of at most
512 KiB (`docs/contracts/layout-profiles.md`) whose `target` is `timeseries`, is read under
that profile instead of the plain CSV parser; an `assay` upload with a `samples` profile
is read into samples and assay results instead of the plain assay CSV parser. A
`delimited` profile takes `.csv`, `.tsv` and `.txt` files whose MIME type is CSV, plain
text or `text/tab-separated-values`; a `workbook` profile takes an `.xlsx` file that opens
as a ZIP archive (`415` otherwise). A profile that does not validate, or one whose
`target` does not match the `file_kind`, is `422 layout_profile_invalid`; a name the
profile's container does not take is `422 layout_container_mismatch`; an `.xlsx` without
a profile is `422 layout_workbook_profile_required`; and an `.xls`, `.xlsm` or `.xlsb`
is `422 layout_workbook_format_unsupported`. None creates a data source. A file
that does not match its profile fails the ingestion job permanently with a `layout_*` or
plain CSV code naming the cell. The same bytes under another profile on the same run are
`409 source_interpretation_conflict` (`docs/contracts/source-interpretation.md`,
"Profiled table adapter"). `GET /api/upload/limits` reports the profiled extensions,
media types and field bound beside the plain ones.

An `assay` upload with an `assay_reader` form field,
`{"reader": "cedex_bio_ht", "analytes": {"GLN2B": "glutamine_conc", "LDH2B": null}}`, reads
a `.txt` Roche Cedex Bio HT export (software 5.0.0.1206, 6.0.0.1905 or 7.0.0.2410) into
samples and assay results. Each test code in the file must be a key of `analytes`; a
metric code reads that test's results as that metric and `null` sets them aside. The
export states no draw time, so the reader sets no sample time: an existing sample keeps
its own, a new one is created untimed, and each result's `metadata.measured_at` holds
its measurement time in UTC. The field sent with another `file_kind`, with a
`layout_profile`, or not validating is `422 assay_reader_invalid` and creates no data
source. A file the reader refuses fails the ingestion job permanently with a `bio_ht_*`,
`layout_*` or plain CSV code naming the row and field; the same bytes under another map
on the same run are
`409 source_interpretation_conflict` (`docs/contracts/source-interpretation.md`,
"Cedex Bio HT reader").

`{"reader": "vi_cell_xr", ...}` reads a `.txt` Beckman Vi-CELL XR 2.06.3 report and
`{"reader": "nucleoview", ...}` a `.csv` ChemoMetec NucleoView NC-200 report, each into one
sample's assay results. `analytes` maps each result line's key, such as
`"Total viable cells / ml (x 10^6)"` or `"Live (cells/ml)"`, to a metric code or `null`, and
must name every result the report holds. The unit is the one the key states; no value is
scaled. A file the reader refuses fails the ingestion job permanently with a `report_*`,
`value_not_numeric`, `timestamp_*` or plain CSV code naming the line
(`docs/contracts/source-interpretation.md`, "Analyser report readers").

`POST /api/upload/file-kind` (multipart `file`, the first 64 KiB of a CSV is enough) answers
`{"file_kind": "timeseries" | "assay" | null}`: the kind whose parser the header fits, or
`null` when it fits both or neither. The upload form uses it to preselect the kind.

`GET /api/data/normalized` lists one run's normalized measurements with quality, validation
flags and metric-version lineage, narrowed by `quality`, `measurement_type_id` and the
inclusive `start_hours` and `end_hours` when given; the Quality tab reads one metric's rows
from it.

### Ingestion

`GET /api/ingestions` (workspace-wide, paginated, `since` and repeatable `status` filters),
`GET /api/runs/{run_id}/ingestions` (repeatable `status` and one worker `kind`, such as
`reverse_remap`), `GET /api/ingestions/{job_id}` (per-step timings and
counts, attempt and last-error fields), `POST /api/ingestions/{job_id}/retry`, and
`POST /api/ingestions/{data_source_id}/reprocess`. Reprocessing creates a new job and new
raw, normalized and curated rows, keeps the earlier raw rows, and preserves confirmed
metric mappings. `POST /api/data-sources/{data_source_id}/channel-rules` pins a profiled
source to a newer approved revision of its source profile and reprocesses it under that
revision's channel rules (`docs/contracts/source-profiles.md`). A missing retained source file is `404 {"code": "source_file_missing", ...}`.
Lease, retry and replay rules: `docs/contracts/ingestion-worker.md`.

### Runs

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/runs`, `/api/runs/facets`, `/api/runs/summary` | List with filters and pagination (`flagged=true` keeps runs with a `suspect` or `bad` measurement); facet counts; per-run quality counts, headline trend and metric columns for one page of runs |
| `POST` | `/api/runs/compare` | Sparse multi-run comparison, `docs/contracts/run-comparison.md` |
| `GET` | `/api/runs/{run_id}` | Detail |
| `PATCH` | `/api/runs/{run_id}` | Scientist; `Idempotency-Key`; `name`, `description`, `status` (`draft`, `running`, `completed`; never `archived`); 200 receipt |
| `DELETE` | `/api/runs/{run_id}` | Admin; `Idempotency-Key`; sets `status = archived`, optional `reason` for the audit row; 200 receipt |
| `GET` | `/api/runs/{run_id}/data` | `docs/contracts/run-data.md`; `max_points` 10–10000 (default 1000), `quality` list |
| `GET` | `/api/runs/{run_id}/export` | Streamed ZIP, see below |
| `GET` | `/api/runs/{run_id}/acquisitions` | Recorded acquisitions of one run, metadata only; `source_kind`, `search`, `ids`, `limit` 1–200 (default 50), `offset` |
| `GET`/`POST` | `/api/runs/{run_id}/events` | Run events; `POST`: technician, `Idempotency-Key`, 201 receipt |
| `GET`/`POST`/`PUT` | `/api/runs/{run_id}/phases[/{phase_id}]` | Explicit process phases anchored by events, timestamps or relative time; never inferred; `POST` 201 / `PUT` 200 receipt: technician, `Idempotency-Key` |

Run writes answer a run command receipt: `result` names the object written and the run's
`data_revision` after the command, with `Command-Receipt-ID`, and `Command-Replayed: true` on
a replay. Read the changed run back through `GET`.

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

Study commands are implemented; [study planning](../../docs/contracts/study-planning.md)
owns design, binding, lifecycle and history rules. All reads are viewer-scoped and
private/no-store. Lists use `limit` 1–200, `offset`, `status` and literal `search`;
`run_count` excludes archived runs just as `GET /api/runs?experiment_id=` does.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/experiments`, `/{id}`, `/{id}/activity`, `/owners`, `/facets` | Viewer; scoped list, detail, history and discovery |
| `POST /api/experiments`, `PATCH /api/experiments/{id}` | Scientist; planning capability, `Idempotency-Key`; update also requires experiment `If-Match` |
| `GET`/`PUT /api/experiments/{id}/factors`, `/{id}/design-units`, `/{id}/conditions` | Viewer / scientist; command uses planning capability, retained receipt and experiment `If-Match` |
| `POST /api/experiments/{id}/runs`, `/{id}/runs/{run_id}/unassign` | Scientist; explicit execution binding/unassignment under the planning command protocol |
| `POST /api/experiments/{id}/transitions` | Scientist for lifecycle actions; admin for archive/restore/legacy classification; planning command protocol |
| `GET`/`PUT /api/experiments/{id}/responses` | Viewer / scientist; write requires responses capability, `Idempotency-Key` and experiment `If-Match` |
| `POST /api/experiments/{id}/responses/recompute` | Scientist; responses capability, `Idempotency-Key` and experiment `If-Match`; 202 reference-only receipt or whole-request refusal |
| `GET /api/experiments/{id}/response-jobs`, `GET /api/response-jobs/{id}` | Viewer; retained batch/job state |
| `POST /api/response-jobs/{id}/cancel` | Scientist; `If-Match: "response_job:<id>:<control_revision>"`; cancellation does not require responses enabled |
| `POST /api/experiments/{id}/responses/preview` | Scientist; responses capability; 200 `committed: false`, no `Idempotency-Key` or `If-Match` |

[Response jobs](../../docs/contracts/scientific-response-jobs.md) defines recompute,
preview, retry and preparation limits. Preview refusals include 413 for request/input/
payload limits, 429 admission limits, 503 runtime/busy, 504 deadline, 409 changed
plan/context and 403 revoked authority.

### Samples and assay results

`GET`/`POST /api/runs/{run_id}/samples`, `GET /api/samples/{sample_id}`,
`GET`/`POST /api/samples/{sample_id}/assay-results`, `GET /api/runs/{run_id}/assay-results`
(filter by sample, metric, quality). Assay results identify their metric by
`measurement_type_id`, `metric_code` and `measurement_type_version`; `measurement_id` is
set when a result has been materialised into the curated `Measurement` surface. Sample
phase is the string `phase_label`.

Both `POST` routes take a technician and `Idempotency-Key` and answer `201` with a run
command receipt naming the `sample` or `assay_result` and the run's `data_revision`; read
the body back through `GET`. A duplicate sample code in the run is
`409 sample_code_exists` with the `sample_code`. A catalogue change during an assay write
is `409 scientific_catalogue_changed` with `Retry-After: 1`.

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
`POST /api/metric-mappings/{id}/confirm`. Both writes take a technician and
`Idempotency-Key`. Confirmed mappings survive reprocessing.

`PUT /api/data-sources/{id}/clock-alignment` with `{"kind": "run_zero"}` declares that
an elapsed-time-only source starts at the run's zero; `DELETE` withdraws it. Both take
a technician and `Idempotency-Key` (`docs/contracts/source-interpretation.md`).

`/api/curation/measurements/{mark-invalid,mark-suspect,restore-quality,deviation-note}`,
`/api/curation/measurements/{id}/edit-value`, `/api/curation/metric-mappings/{id}/remap`,
`/api/curation/data-sources/{id}/columns/remap-metric`,
`/api/curation/actions/{id}/reverse`, `GET /api/runs/{run_id}/curation-actions`, and
`GET /api/runs/{run_id}/curation-metrics` (the run's metrics with curatable rows). All
mutations take a scientist and `Idempotency-Key` and go through `CorrectionService`;
remaps update the mapping and reprocess the data source. Rules: `docs/contracts/measurement-rw.md`.

### Analysis

`GET /api/analysis-runs` (filter by `file_id`, `run_id`), `GET /api/analysis-runs/{id}`,
`GET /api/runs/{run_id}/derived-metrics`, `POST /api/runs/{run_id}/derived-metrics/recompute`.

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

`GET /api/activity?limit=` (1–20, default 6) returns `{events: [{kind, count, latest_at,
earliest_at, run_id, label}]}`, newest first. `kind` is `runs` (runs created; archived runs
excluded) or `analyses` (analysis runs). Rows of one kind created at most five minutes after
the previous one form one event, so a bulk load is one event with its full `count`; an event
of one row carries its `run_id` and a `label` (the run name or the analysis type).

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

Every write stages an `audit_logs` row in the same transaction. The first administrator on
an empty database comes from `python -m app.db.bootstrap_admin`, which refuses to add an
administrator to a database that already holds accounts unless `--force-add` is passed and
never rewrites an existing password.

### Delegated credentials

[Delegated credentials](../../docs/contracts/delegated-credentials.md) owns the scope,
resource ceiling, lifetime, revocation and authority rules. The runtime route inventory
is `app/core/delegated_policy.py`; operations are default-denied.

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
lost secret delivery by listing/revoking the unused credential and minting another.

### Local MCP adapter

`make mcp-serve` starts the local stdio adapter under one delegated credential; it
adds no HTTP route. The [adapter contract](../../docs/contracts/local-mcp.md) and
[generated guide](../../docs/contracts/mcp/agent-guide.md) define its eight tools,
refusals and receipt recovery.

### Prepared study matrix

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

### Descriptive study summary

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
pins. Completing a study does not enqueue computation or publish a report.

### Typed scientific queries

| Routes | Role and response |
| --- | --- |
| `POST /api/scientific-queries` | Viewer; typed `series`, `responses` or `table` result; private/no-store |
| `POST /api/scientific-queries/estimate` | Viewer; discovery, limits and refusal estimate without extracting observations; private/no-store |

[Scientific queries](../../docs/contracts/scientific-queries.md) owns the closed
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
| `POST /api/artifacts`, `/{id}/versions`, `/{id}/refresh`, `/{id}/archive` | Technician; artifacts capability and `Idempotency-Key`; all except create need `If-Match` |
| `GET /api/artifact-materialization-requests[/{id}]` | Viewer; durable async state |
| `POST /api/artifact-materialization-requests/{id}/cancel` | Technician; retained command receipt |

Create returns 201; async preparation returns 202. Command headers include
`Command-Receipt-ID` and `Command-Replayed: true` on replay. Missing/stale preconditions
return 428/412; changed input, mismatched idempotency key and busy commands return 409.
Commands require the default-off `artifacts` capability; reads and preview remain
available without it.

### Editable boards

[Boards](../../docs/contracts/boards.md) owns arrangement, current/pinned bindings,
whole-document replacement and citation rules. Responses are private/no-store;
hidden objects return generic 404 and invalid cursors 422.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/boards[/{id}]` | Viewer; detail ETag `"board:<id>:<record_revision>"` |
| `POST /api/boards` | Technician; artifacts capability, `Idempotency-Key`; 201 receipt |
| `PUT /api/boards/{id}`, `POST /api/boards/{id}/archive` | Technician; artifacts capability, `Idempotency-Key` and board `If-Match` |

Citation validation returns 422; missing/stale preconditions return 428/412. Removing
a board item does not delete its retained evidence.

### Starter templates

[Boards](../../docs/contracts/boards.md) defines the code-owned templates, typed
bindings, atomic instantiation and shared aggregate budget.

| Routes | Role and protocol |
| --- | --- |
| `GET /api/templates[/{key}]` | Authenticated global definitions |
| `POST /api/templates/{key}/preview` | Viewer; ephemeral item previews |
| `POST /api/templates/{key}/instantiate` | Technician; artifacts capability and `Idempotency-Key`; 201 board receipt with `Location` |

Responses are private/no-store. Hidden objects return generic 404; binding and budget
refusals return 422, moved inputs 409 `inputs_changed`, and whole-template deadline
exhaustion 503 `template_deadline_exceeded`. A receipt replay returns the original board.

### Report publications

[Report publication](../../docs/contracts/report-publication.md) owns the frozen
manifest, reviewed pins, live board relationship and source-status projection.

| Routes | Role and protocol |
| --- | --- |
| `POST /api/boards/{id}/publish` | Human scientist; reports capability, `Idempotency-Key`, board `If-Match`; 201 receipt |
| `GET /api/report-publications[/{id}]` | Viewer; immutable detail ETag `"report_publication:<id>:1"` |

Responses are private/no-store; receipts carry `Command-Receipt-ID`, `Location` and
`Command-Replayed: true` on replay. Service/delegated publication returns 403
`human_publisher_required`; missing/stale preconditions return 428/412; pin, freshness,
coherence and input conflicts return 409; publication budgets return 413. Hidden
editions return generic 404. Publishing requires the default-off `reports` capability. The contract's
unresolved layout and source-digest restrictions still apply.

### Prepared study exports

`GET /api/experiments/{id}/export` is viewer-scoped and private/no-store, with
`representation=design|matrix` and `format=json|csv`. Matrix export uses the matrix
selectors; `completion_snapshot_id` selects frozen evidence. An original unavailable
completion returns 409 `completion_responses_unavailable` for matrix export while
its design remains readable. The [response jobs contract](../../docs/contracts/scientific-response-jobs.md)
owns cohort, CSV, historical selection and payload limits.

## Example session

```bash
curl -X POST http://localhost:8100/api/upload -H "X-API-Key: <key>" \
  -F "file=@backend/sample-data/synthetic_data_01.csv"
export RUN_ID=<run_id from the response>
curl -H "X-API-Key: <key>" "http://localhost:8100/api/runs/$RUN_ID/data?series_representation=acquisition-v1"
```
