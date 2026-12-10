# Engineering conventions

Default backend API and database rules where no domain specification overrides them.

## List pagination

List endpoints use one of two forms from `backend/app/core/listing.py`:

- **Cursor pagination:** for unbounded lists (artifacts, versions, boards, report editions, vessels). Takes `limit` and `cursor`; returns `items` and `next_cursor` (`null` on the last page), ordered newest-first by `(timestamp, id)`. Cursors are scoped to the listing, workspace, and filters; foreign or malformed cursors raise `CursorInvalid` (`422 invalid_cursor`).
- **Offset pagination:** for planning lists and tables showing total counts (`OffsetPage` carrying `total`, `limit`, and `offset`).
- **Search escaping:** all user-supplied `ILIKE` patterns pass through `escape_like` with `escape="\\"` so `\`, `%`, and `_` match literally.

### Ingestion filename search

`GET /api/ingestions?search=<text>` matches a literal, case-insensitive substring of the uploaded
filename. The server applies the workspace and list filters before counting and paging. Jobs
without an uploaded filename are excluded when this filter is active. Results are newest first.

The Data library keeps the filter in `?search=` and returns to the first page when it changes.
Global search uses the same API and order for its Ingestions group, with up to five matching jobs.
Each result opens that job in the Data library and offers a separate link to its run when available.

## Service refusals and error envelopes

Services, workers, and parsers raise `Refusal` (or a subclass) from `backend/app/kernel/refusals.py`, carrying status kind, snake_case `code`, context fields, and optional headers (such as `Retry-After`). `NotVisible` renders as generic `404 {"code": "not_found"}`. One handler in `backend/app/main.py` renders all `Refusal` exceptions; routes add `Cache-Control: private, no-store` via `private_refusals()`. Parser input errors subclass `CodedError`.

### Unprocessable content

Every `422` response uses `UnprocessableContent` (`backend/app/api/refusals.py`) and never returns a plain-string `detail`. Its `detail` is one of:

- FastAPI's structured field-error list;
- `NulCharacterRefusal` (`{"code": "nul_character", "location": [...]}`);
- `CodedRefusal` (`code`, optional human-readable `message`, and context fields).

`scripts/check_string_refusals.py` rejects plain-string `422` refusals in `backend/app`.

### Shared refusals and parse errors

- Every `403`, `404`, and `409` returns a coded `detail` (except `429` rate limits, which return plain text). `declare_shared_refusals` injects OpenAPI error schemas from route dependencies (`get_authorization_context`, `require_platform_admin`, idempotency keys, and command runners declaring `409 command_busy`).
- **NUL rejection:** PostgreSQL rejects `U+0000` in text and JSON. Application-wide `refuse_nul_characters` rejects NUL bytes in paths, query parameters, form fields, filenames, and JSON keys/strings with `422 nul_character` and `location` path. Uploaded file bytes are inspected during ingestion instead.
- **Unparseable bodies:** invalid UTF-8 or malformed multipart syntax returns `400`; valid UTF-8 that fails JSON parsing returns `422 json_invalid`.

## Idempotency keys

A workspace command requires `Idempotency-Key` (`require_idempotency_key`; missing returns `422 idempotency_key_required`) whenever retrying can create a duplicate object or overwrite a concurrent edit not guarded by `If-Match` or a state check. This applies to all object-creating commands, metric mapping updates, clock-alignment declare/withdraw, and sample or assay corrections. Other commands use `optional_idempotency_key` (the runner generates an internal key when omitted). Invalid key syntax always returns `422 idempotency_key_invalid`.

## Request typing and OpenAPI schemas

- **Strict JSON numbers and timestamps:** JSON request bodies use `StrictNumber` / `FiniteNumber` (rejecting booleans and numeric strings), `JsonInteger` (rejecting booleans and non-integers), and `TimestampText` (ISO 8601 strings only, rejecting Unix epochs). Run origin, event, phase, and sample instants require an explicit UTC offset and normalize to UTC. Request models do not use `strict=True` globally because FastAPI validates bodies in Python mode where string UUIDs and timestamps would fail.
- **Defaulted response fields:** response models inherit `ResponseModel` so fields always emitted by the serializer are marked required in OpenAPI.
- **State vocabularies:** response state fields use `Literal` or enums captured in the golden OpenAPI snapshot and mirrored as closed `z.enum` schemas on the frontend (`state-vocabularies.test.ts`).

## Revision counters

| Counter | Owner | Advances on |
| --- | --- | --- |
| `record_revision` | Experiment, board, artifact, source profile, vessel | Any edit to the record (supplies `If-Match` ETag) |
| `context_revision` | Experiment | Design, membership, reference, response, binding, or analysis plan changes |
| `revision` | Experiment analysis plan | First pin (`1`) and each authored plan revision |
| `data_revision` | Run | Changes to scientific or plot inputs |
| `control_revision` | Job, active pilot catalog plan | State transitions and cancel requests (not heartbeats) |
| `result_record_revision`, `run_revision`, `manifest_revision`, `schema_revision` | Receipts and snapshots | Immutable snapshot stamps |

## Timestamps and clock reads

- All timestamp columns are `TIMESTAMP(timezone=True)` defaulting to `CURRENT_TIMESTAMP`. Database connections open in UTC.
- All clock reads in `backend/app` go through `backend/app/core/clock.py` (enforced by `backend/ruff-clock.toml`): database clocks (`statement_time()`, `clock_time()`, `transaction_time()`, `database_now()`, `transaction_now()`) for every timestamp compared against a database stamp or deadline; `utc_now()` only for uncompared metadata and signed-link expiry.
