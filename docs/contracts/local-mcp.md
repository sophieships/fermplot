# Local MCP adapter

**Status:** Locked on 2026-09-06
**Scope:** `backend/app/mcp/`, `docs/contracts/mcp/`, `make mcp-serve`, `make mcp-guide`
**Related:** `delegated-credentials.md`, `boards.md`, `artifacts.md`, `scientific-queries.md`,
`study-planning.md`

The adapter is transport, never another calculator. It is a local stdio MCP server that
an agent runtime starts on the scientist's own machine; every tool call is one HTTP
request to the existing API under the delegated credential the environment supplies, and
the API alone decides visibility, budgets, authority and science.

## Protocol and packaging

The server is built on the official Python SDK, `mcp==2.1.1`, pinned in the backend's
`mcp` dependency group (included by the `test` group). That SDK's newest protocol revision
is `2026-07-28`; the session negotiates downward to what the client supports. The
transport is stdio only: no hosted HTTP, no OAuth, no service principal. `make mcp-serve`
runs `python -m app.mcp`; stdout is the protocol channel and every log line goes to stderr.

`app.mcp` imports nothing from the API runtime — no models, database or auth module — so
it starts with only three environment variables:

| Variable | Meaning |
| --- | --- |
| `FERMPLOT_API_ORIGIN` | Bare `http(s)://host[:port]` origin of the API; no path, query or userinfo |
| `FERMPLOT_API_TOKEN` | One delegated secret, `fp_` plus 43 base64url characters |
| `FERMPLOT_WORKSPACE_ID` | The workspace UUID sent as `X-Workspace-ID` on every request |
| `FERMPLOT_APP_ORIGIN` | Optional origin for human links; defaults to the API origin |
| `FERMPLOT_API_TIMEOUT_SECONDS` | Optional request timeout; default 60 |

A value that is not an `fp_` secret — a session JWT, a cookie value, a legacy API key —
is refused at startup, before any request is built. The adapter never reads a cookie jar,
never sends `Cookie`, never follows a redirect (a 3xx is a refusal), and never fetches a
URL a response names: the human link is built from `FERMPLOT_APP_ORIGIN` and the board
or experiment identity in the receipt, not from a `Location` header, and the Compare link from the same
origin and the run ids and metric codes the agent passes.

## The nineteen tools

Exactly these tools exist; an unknown tool name is refused by the SDK. Their curated
definitions, JSON schemas and the agent guide are generated into `docs/contracts/mcp/`
(`tools.json`, `agent-guide.md`) by `make mcp-guide`, and a unit test fails when the
committed copies are stale.

| Tool | Routes | Effect |
| --- | --- | --- |
| `get_capabilities` | `GET /api/capabilities` | Adapter build, pinned SDK and protocol, the API's live projection and a plain restriction sentence |
| `find_experiments` | `GET /api/experiments` | Bounded experiment search; a fixed-run credential is refused with `delegated_resource_denied` and no counts |
| `find_study_design` | `GET /api/experiments/{experiment_id}/factors`, `…/design-units`, `…/conditions`, `…/responses` | One page of one part of an experiment's authored design, with the ids the edit tools patch and retire by |
| `find_runs` | `GET /api/runs` | Authorized runs by ids, experiment, text or status, with stable ids and `data_revision` |
| `list_templates` | `GET /api/templates` | Immutable starter templates and their typed slots |
| `query_science` | `POST /api/scientific-queries[/estimate]` | One typed query or its estimate; no persistence |
| `preview_evidence` | `POST /api/templates/{key}/preview` | Whole-template ephemeral evidence; 422 refusals become repair diagnostics |
| `find_artifacts` | `GET /api/artifacts`, `GET /api/artifacts/{artifact_id}`, `GET /api/artifact-materializations/{materialization_id}` | A filtered page of artifacts, one artifact with its head evidence, or one saved materialization: the ids a board item or a citation names |
| `preview_artifact` | `POST /api/artifacts/preview` | One unsaved artifact spec's ephemeral evidence; 422 refusals become repair diagnostics |
| `get_compare_link` | none | The human Compare link for up to 12 runs and optional metric codes; sends no request |
| `create_draft_evidence` | `POST /api/templates/{key}/instantiate`, `GET /api/boards/{board_id}` | Idempotent draft board from a template under the caller's `draft_key`, the board with its attribution and the human link |
| `create_draft_artifact` | `POST /api/artifacts` (inline preparation only), `GET /api/artifacts/{artifact_id}` | Idempotent draft artifact and its first materialization under the caller's `draft_key`, with its head evidence |
| `create_draft_board` | `POST /api/boards`, `GET /api/boards/{board_id}` | Idempotent draft board, `grid` or `document`, with items, layout and narrative citations, the board and the human link |
| `create_draft_study` | `POST /api/experiments` | Idempotent `planned` experiment under the caller's `draft_key`, owned by the credential holder, with its `record_revision` and the human link |
| `edit_study_factors` | `PUT /api/experiments/{experiment_id}/factors` | One atomic batch of factor upserts and retirements at a named `record_revision` |
| `edit_study_design_units` | `PUT /api/experiments/{experiment_id}/design-units` | One atomic batch of planned-unit upserts and retirements at a named `record_revision` |
| `edit_study_conditions` | `PUT /api/experiments/{experiment_id}/conditions` | One atomic batch of condition assignments and clears at a named `record_revision` |
| `edit_study_responses` | `PUT /api/experiments/{experiment_id}/responses` | One atomic batch of response upserts and retirements, each with its scientific spec, at a named `record_revision` |
| `get_operation` | the eight draft routes and the two reads after them | Durable outcome of a draft command by `draft_key`; a lost response is recovered by replaying the same key |

The complete set of operations the adapter can ever issue is the `ROUTES` table in
`app/mcp/client.py`; a unit test holds it equal to the delegated route policy. No
tool publishes, exports, starts an experiment, assigns runs, mutates science, edits boards or
manages credentials. The adapter never calls `PUT /api/boards/{board_id}`, artifact
versions or refresh, any archive, publication or export route, `preparation: "async"`, an
experiment transition, run assignment or response preview; an agent revises a board by
drafting new artifacts and a new board. `get_operation` and the four `edit_study_*` tools
publish `destructiveHint: true`: an edit can retire a factor, unit or response, and
`get_operation` repeats an edit whose first attempt may never have reached the API.

Request bodies are the API's own request models, imported from `app.schemas`:
`SeriesQuery`, `ResponsesQuery`, `TableQuery`, `TemplateBindings`, the four artifact specs
(`TimeseriesSpec`, `ResponseTableSpec`, `KpiSpec`, `MarkdownSpec`), `BoardCreate`,
`ExperimentCreate`, `FactorBatch`, `UnitBatch`, `ConditionBatch` and `ResponseBatch` with
the `ScientificSpecV1` it carries. The adapter therefore runs the same field and
cross-field validators the API runs, including before-validators that fill a value (an
`event_value:v1` `exact` selection takes `tolerance_hours` 0), and an input they refuse
is refused before any request is sent. `ExperimentCreate` keeps `owner_membership_id`;
the API answers a delegated create that names an owner with
`403 delegated_study_owner_fixed`. `app/mcp/schemas.py` holds only
the arguments the API reads as query parameters, path segments or headers, including an
experiment edit's `record_revision`. The adapter imports no
database model: the import-linter contract `mcp-models` forbids `app.models` at any
depth, so a request model reaches the adapter only while its module imports none.
Outputs are the API's own response bodies, unchanged, under the tool's structured content.

## Refusals, repair and untrusted content

Every refusal is an `is_error` result whose text is JSON `{code, status, detail, repair}`.
`code` and `detail` are the API's own safe diagnostic shape (the API never echoes a hidden
identity or a credential); `repair` is a fixed sentence keyed by the code in
`REPAIR_HINTS`, never derived from response content. Adapter-side codes are
`response_lost`, `unknown_operation`, `draft_key_reused` and `api_unreachable`.

Titles, names, narrative text, warnings and diagnostics in tool inputs and API responses
are product data. They are passed through verbatim and cannot change which routes the
adapter calls, which origin it talks to, or which credential it presents: those come from
the environment and the `ROUTES` table only. An input that names a field the closed
schema does not declare is refused before any request is sent.

## Draft commands and lost responses

Every create and edit tool records the command in an in-process journal before sending
it, with the caller's `draft_key` as the API `Idempotency-Key`. A journal entry holds the
API operation (`templates.instantiate`, `artifacts.create`, `boards.create`,
`experiment.create`, `experiment.factors.edit`, `experiment.units.edit`,
`experiment.conditions.edit` or `experiment.responses.write`) and the exact arguments
sent. The API's command
receipt is the durable record; the journal only remembers what was sent. If no response
arrives the tool returns `response_lost` and `get_operation(draft_key)` dispatches on the
recorded operation and repeats the identical command, so the API replays its receipt
(`Command-Replayed: true`) and one key yields one write.

Each operation is one `DraftKind` record in `app/mcp/drafts.py` (operation, tool, routes,
sender, result); the experiment kinds are in `app/mcp/studies.py`. The tool route table and
`get_operation` are derived from those records.

A refusal settles a command only on its first attempt: the API answered that request, so
it did not commit, and the key is released for repaired arguments under any operation.
Once an attempt has ended without an answer, a later refusal is returned with the
`operation_id` and the entry stays open, because the API checks admission (`429`) and
live authority before it looks up the receipt and can refuse the repeat of a command that
committed. `get_operation` then repeats the command again.

Key reuse has two scopes. Within one adapter process, a `draft_key` reused for another
operation or with different arguments is refused as `draft_key_reused` while the first
command is outstanding or committed. The API scopes a key to its operation: the same key
with a different body under the same operation is `409 idempotency_key_mismatch`, and
the same key under another operation is a separate command, so after a restart only a
fresh key per draft keeps one key to one write.

`POST /api/artifacts` looks up the receipt before it prepares the spec, as template
instantiation does, so the repeat of a committed draft is answered from its receipt even
when the same spec would no longer prepare.

After a process restart the journal is empty: `get_operation` answers
`unknown_operation` and the agent repeats the same draft call with the same key, which
the API replays. There is no `GET /api/operations/{id}` in this build.

`create_draft_artifact` sends `preparation: "inline"`, so the artifact has its first
materialization when the command commits. Its result carries the receipt, `artifact_id`,
and, from the artifact read that follows, `head_materialization_id`: the id a
`markdown:v1` citation node and a board citation name. A refused read is reported as
`artifact_refusal` beside the receipt, as `board_refusal` is for a board.

## Experiment drafting

`create_draft_study` sends the fields the agent gave; the API creates the experiment
`planned` and owned by the credential holder's membership. Each `edit_study_*` tool
takes the API's batch for its part under `batch`, the `experiment_id` and the
`record_revision` the batch was planned against, and the adapter sends
`If-Match: "experiment:<experiment_id>:<record_revision>"`, the experiment ETag
[experiment planning](study-planning.md) defines, built by the API's own `versioned_etag`. The
journal records that revision with the batch, so `get_operation` repeats the same
`If-Match` and the API replays the receipt before it checks the precondition. A person's
change since that revision is `412 precondition_failed`, which releases the key.

An edit sends only the fields the agent set: a patch by `id` changes only the fields it
names, as the API's partial upsert reads them. A result carries the receipt,
`experiment_id`, the `record_revision` the command produced (from the receipt's
`result`) for the next edit and the human link
`<FERMPLOT_APP_ORIGIN>/experiments/<experiment_id>`. No read follows an experiment command:
`find_study_design` returns the ids an edit created, and `find_experiments` the experiment's
status and current `record_revision`.

The adapter offers no unit or metric catalogue, so a numeric factor or a response spec's
`output` takes a unit id the human supplies or `dimensionless: true`.

## Delegated draft authority (2026-09-07)

`backend/app/core/delegated_inventory.py` classifies the artifact, template and board
operations. The adapter needs `GET /api/templates`, `GET /api/templates/{key}`
(`templates:read`, either resource mode), `POST /api/templates/{key}/preview`
(`templates:read`, workspace mode), `POST /api/templates/{key}/instantiate`
(`templates:read` and `artifacts:draft`, workspace mode) and
`GET /api/boards/{board_id}` (`artifacts:read`, workspace mode). It also calls
`POST /api/artifacts/preview`, `POST /api/artifacts` and `POST /api/boards`
(`artifacts:draft`, workspace mode) and `GET /api/artifacts`,
`GET /api/artifacts/{artifact_id}` and
`GET /api/artifact-materializations/{materialization_id}` (`artifacts:read`, workspace
mode). The API also allows board editing with `artifacts:draft`; the adapter does not
call it. See [delegated credentials](delegated-credentials.md#draft-evidence).

For experiments the adapter calls the four design reads, `GET …/factors`,
`GET …/design-units`, `GET …/conditions` and `GET …/responses` (`experiments:read`), and
`POST /api/experiments` with the four design writes `PUT …/factors`,
`PUT …/design-units`, `PUT …/conditions` and `PUT …/responses` (`experiments:draft`),
all workspace mode. The API refuses an edit to an experiment that is not `planned` as
`403 delegated_study_not_planned`, and keeps run assignment, transitions and response
preview denied to every delegated credential. See
[delegated credentials](delegated-credentials.md#experiment-drafting).
Recorded factor edits require an open execution binding and a scientist's session on the
active experiment. The drafting scope can author planned factor values.

The artifact and board authority checks admit `credential_kind = 'delegated' AND
principal_type = 'user' AND session_id IS NULL AND credential_expires_at IS NOT NULL
AND api_key_fingerprint IS NULL`. Those branches are defined in
`0029_artifact_graph.py` and `0030_editable_boards.py`; `0031_delegated_credentials.py`
creates credential storage, not those authority branches.
A draft is attributed to the human who minted the credential: `creator` and `author`
carry that human's `principal_id`, `principal_type: "user"` and
`credential_kind: "delegated"`. Under [boards](boards.md), `authorship` is `human`
because it derives from `principal_type` alone. The adapter returns the board
unchanged; `credential_kind` distinguishes delegated work from the human's own session.

`tests/test_mcp_workflow.py` runs the whole draft workflow under a credential a
signed-in scientist minted, including an in-flight read withheld by a concurrent
revocation, the `private, no-store` header on every refusal, `409
idempotency_key_mismatch` on a reused key, and recovery through `get_operation`.
`tests/test_mcp_drafting.py` drafts a grid board through MCP alone under a credential
holding only `artifacts:read` and `artifacts:draft`: an overlay of six runs, two KPIs, a
response table and a narrative citing the overlay. It also recovers a lost artifact
create and a lost board create through `get_operation` with no second row.
`tests/test_mcp_study_drafting.py` drafts a whole planned experiment through MCP alone under
a credential holding only `experiments:read` and `experiments:draft`, recovers a lost
edit with no second change, refuses a stale `record_revision` and an edit after a
person starts the experiment, and refuses a create that names an owner.

## Review amendments (2026-09-07)

The following rules apply to every route and tool.

- **Template keys are bounded.** `template_key` is `TemplateKey` in `app/mcp/schemas.py`:
  one catalogue key of the shape `StarterTemplate.key` uses in
  `app/services/starter_templates.py` (`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*:v[1-9][0-9]*$`,
  at most 64 characters), refused by the tool schema before any request is built. A value
  carrying a dot segment, `?`, `#` or a percent-encoded separator sends nothing. A unit
  test drives every tool and compares the requests it emits with `TOOL_ROUTES`, and holds
  `ROUTES` to the delegated policy's allowances.
- **Unsettled draft outcomes stay pending.** After a submission, `409 command_busy`, a
  gateway `502`/`503`/`504` or a transport failure leaves the journal entry `submitted`
  with its key and body unchanged; the refusal carries `operation_id`, and
  `get_operation` repeats the identical command so the API replays its receipt. Only a
  definitive rejection (any other 4xx, including `409 idempotency_key_mismatch` and
  `409 inputs_changed`) marks the entry `refused` and releases the key.
- **Receipt before board.** `create_draft_evidence`, `create_draft_board` and
  `get_operation` return `status`, `operation`, `operation_id`, `receipt`, `board_id` and
  `human_link` from the receipt; the board read that follows is best effort: `board` on
  success, otherwise `board: null` and the refusal under `board_refusal`. A credential
  holding `artifacts:draft` without `artifacts:read` still hands the agent the link.
- **The credential is discarded after the first 401.** `DelegatedCredential`
  (`app/mcp/settings.py`) is the secret's only holder: the launcher takes it out of
  `os.environ` at startup, `AdapterSettings` no longer carries it, and the first
  `401 invalid_token` discards it for the life of the process. Every later call fails
  locally with `credential_unusable` and sends nothing; the agent asks the human for a new
  credential and restarts the adapter.
- **Top-level arguments are closed.** Every tool's generated argument model forbids
  extras and publishes `additionalProperties: false`, so an unknown top-level argument is
  refused before any request, as a nested one already was.
- **`make mcp-serve` is silent on stdout.** The recipe is not echoed, the dependency sync
  (the same groups every other target syncs, so a shared venv loses nothing) reports on
  stderr, and the packaged adapter is the only writer to stdout. The stdio suite launches
  the target itself and asserts the first stdout bytes are the JSON-RPC initialize result.
- **Environment and protocol reporting.** The client is built with `trust_env=False`: no
  proxy or certificate bundle from the scientist's shell shapes the connection.
  `get_capabilities` reports `sdk_protocol_version` (the SDK's newest, `2026-07-28`) and
  `protocol_version` (the one this session negotiated). `get_operation` describes itself
  as replaying the retained receipt for a draft this process issued; after a restart it
  answers `unknown_operation`.
- **Draft keys.** Receipts are keyed per minting human, so the guide tells the agent to
  use a fresh UUID and never to share a key prefix between two agent processes acting for
  the same human.
- **Attribution and validation.** A delegated draft stays `authorship: "human"` with
  `credential_kind: "delegated"`, per the board contract; cross-field
  validators stay on the API and their refusals are forwarded.

## SDK pin (2026-10-21)

The SDK pin moves to `mcp==2.2.0`, the first 2.x release fixed for GHSA-84m7-p3x7-pcfv
(unbounded session accumulation in the StreamableHTTP transport). The adapter uses stdio
only, so that transport is not reachable here; the pin moves so the dependency audit stays
clean. The newest protocol revision is still `2026-07-28`.

## A 401 after submission is an unknown outcome (2026-11-07)

The delegated policy re-reads the credential after the endpoint returns, so a draft
command can commit and still answer `401 invalid_token` when its credential was revoked
while it ran. The adapter cannot tell that 401 from one the edge raised before the
command, so after a submission a `401` joins `409 command_busy` and the gateway
`502`/`503`/`504` as unsettled: the journal entry stays `submitted` with its key and
body, the refusal carries `operation_id`, and a different body under the same key is
`draft_key_reused`. The credential is still discarded, so `get_operation` answers
`credential_unusable` with the `operation_id` instead of replaying. The repair is to
restart the adapter with a new credential from the same human and repeat the same
create call with the same key and arguments: the API replays the receipt if
the command committed, and otherwise runs it or refuses it definitively. A draft whose
credential was already discarded before it was first sent is still `refused`, since
nothing reached the API.

## Any 5xx after submission is an unknown outcome (2026-11-07)

A `500` can follow a commit, for example when the connection drops while the commit is
acknowledged, so after a submission every `5xx`, not only the gateway `502`/`503`/`504`,
leaves the journal entry `submitted` with its key and body, and the refusal carries
`operation_id`. `get_operation` repeats the identical command, and the API's answer to
that replay, its receipt or a definitive refusal, settles the entry. Only a `4xx` other
than `401` and `409 command_busy` marks the entry `refused`.
