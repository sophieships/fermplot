# Engineering conventions

Defaults for new backend code where no other contract decides: pagination, service
refusals, idempotency keys, state vocabularies, experiment and revision terms, and timestamp
defaults. Existing code that differs converts when a change touches it.

## List pagination (2026-09-11)

A list endpoint uses one of two forms.

- **Cursor**, for a list whose rows grow without bound, such as artifacts, their versions
  and materialization requests, boards and report publications. The request takes `limit`
  and `cursor`; the response is `items` and `next_cursor`, which is null on the last page.
  Rows are ordered newest first by `(timestamp, id)`. A page may hold fewer than `limit`
  items; only a null `next_cursor` ends the list. `encode_cursor` and `decode_cursor` in
  `backend/app/services/artifacts.py` are the only cursor codec. The scope string a
  listing passes names the listing, the workspace and any parent or filter, so a cursor
  minted for another listing is refused with `422 invalid_cursor`.
- **Offset**, for the planning lists and any list whose table shows a page count. The
  request takes `limit` and `offset`; the response carries `total`, `limit` and `offset`
  beside its rows, as `ExperimentListResponse` does. `frontend/src/components/table-pagination.tsx`
  is the control for this form.

There is no third form. A list that pages another way, such as keyset `after_id` paging,
moves to the cursor form when the endpoint changes.

## List pagination (2026-10-22)

`backend/app/core/listing.py` is the paging toolkit, and a list endpoint takes what it
needs from it:

- `encode_cursor` and `decode_cursor` are the cursor codec. A cursor that fails to decode
  or names another scope raises `CursorInvalid`, a `Refusal` that renders as
  `422 {"code": "invalid_cursor"}`.
- `escape_like` makes user search text literal in an `ILIKE` pattern: backslash, `%` and
  `_` match themselves. Every pattern built from user text goes through it, with
  `escape="\\"` on the comparison.
- `OffsetPage` carries `total`, `limit` and `offset`, and every offset list response
  extends it. A response that lists its rows before the window sets `paging_after` to the
  field the window follows, so the JSON key order is fixed by the response. A response
  whose bounds are narrower (`ge=1`, a maximum `limit`) redeclares only those fields. A
  frozen response extends `OffsetPaging` instead, which fixes the same key order but
  declares no fields, and declares all three itself.

## Service refusals (2026-09-11)

On the wire every refusal is an `HTTPException` whose `detail` is an object with a
snake_case `code` and any further fields beside it, for example
`{"code": "precondition_failed", "current_record_revision": "4", "etag": "..."}`.

A service raises a plain domain exception that carries what the response needs. The API
layer translates it in one of two places:

- a refusal policy on the router's route class, `no_store_route(..., refusals=...)`, as
  `query_errors` translates `QueryRefused` in `backend/app/api/command_routes.py`;
- a context manager the endpoint enters, in the `command_errors()` family in the same
  file, as `command_errors()` translates the `CommandError` subclasses.

A new service does not subclass `HTTPException`, raise one, or add a `_refuse` helper
that builds one. A service that still does any of these converts when it changes.

## Service refusals (2026-10-22)

This replaces the two translation places above. A service, worker helper or parser that
refuses raises a `Refusal` from `backend/app/kernel/refusals.py`, or a subclass of it.
Its kind sets the status; its code, further fields and headers (such as `Retry-After`)
travel with it. `NotVisible` is the hidden-object `404 {"code": "not_found"}`.

The API renders every `Refusal` in one handler, registered in `backend/app/main.py`. A
route class or endpoint adds only the `Cache-Control: private, no-store` header, through
`private_refusals()` in `backend/app/api/command_routes.py`; it never translates a
refusal type. A refusal with no code answers its text as a plain-string `detail`; only
the `429` rate limit does. Every other refusal carries a code (see "Unprocessable
content" and "Shared refusals").

Parser input errors with a stable code and context subclass `CodedError` from the same
module.

## Unprocessable content (2026-11-22)

Every `422` body is `UnprocessableContent` from `backend/app/api/refusals.py`. Its
`detail` is one of three things:

- FastAPI's list of field errors, declared with FastAPI's own item schema;
- the `nul_character` object (`NulCharacterRefusal`, see the amendment below);
- a coded refusal (`CodedRefusal`): a snake_case `code`, the sentence a person reads as
  `message`, and any context fields beside them.

A `422` never answers a plain-string `detail`. A `Refusal` of kind `invalid` carries
a code, and a message when it has a sentence to show. A curation error raised without
a code answers its class's `code`, or `invalid_curation_request`, with its message.

The app declares `UnprocessableContent` as every operation's `422` (`responses=` on
`FastAPI(...)` in `backend/app/main.py`), so FastAPI adds no `HTTPValidationError`. A
route that names its own refusals declares them with `validation_responses`, whose
schema is one of the details it lists, or `UnprocessableContent` with a code none of them
names. A code the route lists therefore validates only with the fields its details
require. A code whose context fields differ by cause is listed once per set of fields,
as `layout_profile_invalid` is in `backend/app/api/upload_options.py`.

The OpenAPI builder adds named `422` bodies for idempotency keys, development personas,
workspace selectors, and the invalid request codes of routes using `no_store_route`.

## Shared refusals (2026-11-26)

A `403`, `404` or `409` always answers a coded `detail`. A route declares these statuses
when a dependency it takes can answer them; `declare_shared_refusals` in
`backend/app/api/command_routes.py` adds them from the dependency tree when `_openapi`
builds the document:

- `get_authorization_context` (every workspace route): `403` for a role that may not do
  this, `404` for a workspace or object the caller cannot see, `409` for a request that
  names no workspace;
- `require_platform_admin`: `403 platform_admin_required`;
- `require_idempotency_key` or `optional_idempotency_key`: `409`.

A route whose endpoint or dependencies call the workspace command runner (through
`run_scoped_command` or `replay_command`) or call `run_global_command` with
`require_platform_admin` admission declares `409 command_busy` (the `CommandBusy` body) with
the optional `Retry-After` header it sets. `declare_shared_refusals` finds these routes
by following the functions each endpoint references in its code; an idempotency key or a
platform-admin dependency alone does not declare `command_busy`.

Each declared status is the `Refused` body (`CodedRefusal`) beside any details the route
declares itself. A route that lists its own refusals for one of these statuses keeps
them, and the shared branch excludes the codes they name, as `validation_responses` does
for `422`. A route that declares only a description for one of these statuses gets the
shared body under that description.

A route that takes none of these dependencies declares none of them; `/` and `/health`
declare only `200` and `422`. Such a route that can answer one of these statuses declares
it itself with `refusal_responses`.

## Amendment — 2026-11-08: NUL characters are refused at the request boundary

PostgreSQL cannot store NUL (U+0000) in text or JSON, so no request carrying one reaches
a route. A NUL in the path, a query parameter name or value, a form field name or value,
an uploaded file's filename, or any JSON string or object key is refused as
`422 {"detail": {"code": "nul_character", "location": [...]}}` with
`Cache-Control: private, no-store`. The check is one application-wide dependency,
`refuse_nul_characters` in `backend/app/api/nul_characters.py`; a route never checks
NUL itself.

`location` names the first NUL found:

- `["path"]` for the path;
- `["query", name]` for a query parameter, whether the NUL is in its name or its value;
- `["body", name]` for a form field, or for the file field whose filename holds the NUL;
- `["body", ...]` followed by the keys and integer list indices down to the JSON string
  that holds the NUL, ending at the key itself when the NUL is in an object key.

Uploaded file contents are not checked; ingestion parses them. A form field that carries
a JSON document, such as an upload's inline layout profile, holds an escaped `\u0000`
only as text, so its parser refuses the NUL (`layout_profile_invalid` for a layout
profile).

## Request bodies that do not parse

A request body FastAPI's parser cannot read, such as JSON bytes that are not valid UTF-8,
answers `400 {"detail": "There was an error parsing the body"}`. Bytes that decode but
are not JSON are a `422` validation error (`json_invalid`), not this `400`. A route that
reads its body under a size limit refuses a body over that limit with its own `413`
before FastAPI parses it.

Every operation with a request body declares this `400` in the OpenAPI document, whatever
its content type, with the `BodyParseError` schema. `_openapi` in `backend/app/main.py`
adds it; a route never declares it itself. When a route declares its own `400`,
`BodyParseError` is added to it as one more branch. Starlette's form parser refuses a
multipart body it cannot split with a `400` whose detail names the problem: no boundary,
a part without a name, too many fields or files, or a part over its size limit. A
multipart operation declares `MultipartParseError`, whose `detail` is FastAPI's text or
one of Starlette's. Starlette returns `400 {"detail": "Invalid multipart data."}` when
the multipart parser rejects the body syntax. A multipart body cut off inside a part
reaches validation as a missing or invalid field.

## Idempotency keys (2026-11-22)

A workspace command requires `Idempotency-Key` when a repeat of it could store what the
first request did not: a second object, or a second change that neither a state check nor
`If-Match` stops. Its route takes `require_idempotency_key` and answers
`422 idempotency_key_required` without the header.
Any other command takes `optional_idempotency_key`. When the header is absent,
the scoped command runner mints a key, runs the command and writes its receipt as usual;
nothing can replay that receipt, so a repeat is answered from the state it then finds.
Every route that takes the key in either form refuses one outside the accepted pattern
with `422 idempotency_key_invalid`.

The route's dependency is the declaration; the HTTP method decides nothing. The OpenAPI
document is built from it: the header is marked required on the routes that take
`require_idempotency_key`, and each route's 422 names the key refusals it answers. A command
creates an object when its handler can insert a row with a server-assigned identity that
the client learns from the answer: a record, a version or revision, a queued job, an
event, a phase, a sample, an assay result, a note, a curation action, a staged file, a
batch. A command creates nothing when it changes or archives a row the request names,
moves it through its states, sets values on rows that exist, or opens or closes the
association of objects the request names. History, audit, receipt and snapshot rows that
record such a change are not objects for this rule; the state check or `If-Match` stops a
repeat from applying twice. A command that does both is a creating command.

Four cases require the key for commands that create nothing. A metric mapping
update is one because a late retry could overwrite a newer metric or unit choice.
Clock-alignment declare and withdraw name the data
source and not the alignment, so a late repeat of a declaration inserts a new alignment
after a withdrawal, and a late repeat of a withdrawal removes a declaration made after
it. Sample or assay correction is the fourth case: a correction to the current value
returns a successful receipt at the current revision. The key keeps a retry of that
request from adding a correction after somebody else changes the observation.
For other edits of a named row, `If-Match` guards against overwriting a later edit.

Clients may send a key on any command, and the browser does.

## Defaulted fields in OpenAPI responses

A response field that the serializer always sends is required in OpenAPI, even when
Pydantic supplies a default or the value can be null. Use `ResponseModel` for models
with these fields. FastAPI uses the validation schema for request bodies, where
defaulted fields can be omitted. A field the serializer can omit remains optional in
the response schema.

## Numbers and timestamps in JSON request bodies (2026-11-22)

A JSON request body field the OpenAPI document declares as a number takes a JSON number
only; `true`, `false` and a numeric string such as `"1.5"` are a `422` validation error.
A field declared as a date-time takes an ISO 8601 string only; a JSON number, a numeric
string such as `"30"` or a boolean is a `422`, never seconds since 1970. The field types
are `StrictNumber`, `FiniteNumber` where the value must also be finite, and `TimestampText`
in `backend/app/schemas/common.py`. A body model
does not move to `ClosedStrict` or `strict=True` for this: FastAPI validates a body in
Python mode, where strict mode also refuses a well-formed string UUID or timestamp. Form
and multipart fields arrive as strings and keep lax parsing. Integer fields use
`JsonInteger` to refuse `true` and `false` with a `422` validation error. Lax
integer fields accept whole-valued JSON numbers such as `1` and `1.0` and
refuse fractional values such as `1.5`.

Run origin, event, phase bound, and sample instants in JSON requests require an explicit
UTC offset, such as `Z` or `-08:00`. The API returns `422` naming the field if its instant
lacks an offset. It normalizes accepted instants to UTC before storage. An event's
`timezone` records the source time zone for display.

## Vocabulary (2026-09-11)

**Experiment** names one `experiments` row (`Experiment` in
`backend/app/models/experiments.py`). Use experiment in the UI, API paths and new names.
Existing internal names such as `PreparedStudy` and `ResponseInputStudy` use "study"
for the same object.

Each revision counter belongs to one owner and advances for its own reason:

| Name | Owner | Advances when |
| --- | --- | --- |
| `record_revision` | an experiment, board, artifact, source profile or vessel | every change to the record, including those that advance `context_revision`. The revision supplies the `If-Match` ETag for edits ([experiment planning](study-planning.md), [boards](boards.md), [artifacts](artifacts.md), [source profiles](source-profiles.md), [vessels](run-calibrations.md#vessels-and-scale-descriptors)). |
| `context_revision` | an experiment | its scientific context changes: design, membership, references, responses, run bindings or analysis plan revisions ([scientific response jobs](scientific-response-jobs.md)); metadata, label and lifecycle edits leave it alone |
| Analysis plan `revision` | an experiment's analysis plan | first pin at 1, then once per authored change ([analysis plan](analysis-plan.md)) |
| `data_revision` | a run (`runs.data_revision`) | the run's scientific and plot inputs change ([run data](run-data.md)) |
| `control_revision` | a job or control row: jobs (response jobs and artifact materializations among them), the active pilot catalogue plan | each state change of that row; heartbeats do not touch it ([jobs](jobs.md), [scientific response jobs](scientific-response-jobs.md)) |
| `result_record_revision` | a command receipt | never; it records the result's `record_revision` when the command committed |
| `run_revision` | a retained input snapshot (`ScalarSnapshotContext`) | never; it records the run's `data_revision` the snapshot read |
| `manifest_revision` | `RetainedProjection` in `backend/app/services/prepared_cells.py` | never; it is the `run_revision` read back from a retained manifest, compared with the current pointer |
| `schema_revision` | a database identity in retained storage measurements | never; it records the database's Alembic `version_num` |

## State vocabularies

A state field in a response schema is a `Literal` or an enum, so the golden OpenAPI
snapshot holds its vocabulary. A list's status filter takes its machine's vocabulary,
and an undeclared value is a `422`: the run list and facets, both ingestion lists and the
experiment list. The artifact, materialization request and board `state` filters use a regex
`pattern`.

The frontend parses a state vocabulary as a closed `z.enum` in
`frontend/src/lib/validation/`. `state-vocabularies.test.ts` checks that each vocabulary
it lists parses exactly the values the snapshot allows. A vocabulary that a poller
watches also has an open set and a terminal set, which the test checks are disjoint and
together equal the snapshot's values. Pollers, button locks and open-job lists read these
sets, and a poller reads again only while its job is open. A status poller that uses
`boundedStatusRetry` stops after ten failed reads in a row. The runs list keeps a status
from its URL that the vocabulary lacks as a filter that matches no row, and never sends
it to the API.

## Timestamp column defaults (2026-09-11)

Every timestamp column is `TIMESTAMP(timezone=True)`. A new one with a database default has
`server_default=text("CURRENT_TIMESTAMP")` in the model and
`server_default=sa.text("CURRENT_TIMESTAMP")` in its Alembic revision. Existing columns
that use `now()` keep it, because merged revisions are frozen
([migration policy](../pre-v0-1-migration-policy.md)).

Every database engine used by the app, worker or command-line tools opens its sessions
in UTC. Timestamps read from `timestamptz` columns are returned in UTC regardless of the
database default, so the same stored instant has the same JSON form.

## Clock reads (2026-11-08)

Every clock read in `backend/app` goes through `app/core/clock.py`, which names one
function per instant (ADR-0010): `utc_now()` is the
application clock; `statement_time()`, `clock_time()` and `transaction_time()` are SQL
`statement_timestamp()`, `clock_timestamp()` and `now()`; `database_now(db)` and
`transaction_now(db)` read the last two as values. A time compared with a database stamp
or a deadline, whether in a SQL predicate, a CHECK, Python or a later reader, comes from a
database clock, read after the writer's locks when it is a stamp. `utc_now()` stamps only
what nothing compares, and the expiry inside a signed link. `backend/ruff-clock.toml`, run
by `make ci-backend-docstyle`, refuses `datetime.now`, `utcnow`, `today`, `date.today` and
SQLAlchemy's `func.now`, `current_timestamp`, `localtimestamp`, `statement_timestamp`,
`clock_timestamp` and `transaction_timestamp` anywhere else in `backend/app`. SQL written
as text is outside the lint, and reads only the database clock.
