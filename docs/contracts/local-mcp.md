# Local MCP adapter

**Status:** Locked on 2026-09-06
**Scope:** `backend/app/mcp/`, `docs/contracts/mcp/`, `make mcp-serve`, `make mcp-guide`
**Related:** `delegated-credentials.md`, `boards.md`, `artifacts.md`, `scientific-queries.md`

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
identity in the receipt, not from a `Location` header.

## The eight tools

Exactly these tools exist; an unknown tool name is refused by the SDK. Their curated
definitions, JSON schemas and the agent guide are generated into `docs/contracts/mcp/`
(`tools.json`, `agent-guide.md`) by `make mcp-guide`, and a unit test fails when the
committed copies are stale.

| Tool | Routes | Effect |
| --- | --- | --- |
| `get_capabilities` | `GET /api/capabilities` | Adapter build, pinned SDK and protocol, the API's live projection and a plain restriction sentence |
| `find_experiments` | `GET /api/experiments` | Bounded study search; a fixed-run credential is refused with `delegated_resource_denied` and no counts |
| `find_runs` | `GET /api/runs` | Authorized runs by ids, study, text or status, with stable ids and `data_revision` |
| `list_templates` | `GET /api/templates` | Immutable starter templates and their typed slots |
| `query_science` | `POST /api/scientific-queries[/estimate]` | One typed query or its estimate; no persistence |
| `preview_evidence` | `POST /api/templates/{key}/preview` | Whole-template ephemeral evidence; 422 refusals become repair diagnostics |
| `create_draft_evidence` | `POST /api/templates/{key}/instantiate`, `GET /api/boards/{board_id}` | Idempotent draft board under the caller's `draft_key`, the board with its attribution and the human link |
| `get_operation` | the same two routes | Durable outcome of a draft command by `draft_key`; a lost response is recovered by replaying the same key |

The complete set of operations the adapter can ever issue is the `ROUTES` table in
`app/mcp/client.py`; a unit test holds it equal to packet 05's delegated allowances. No
tool publishes, exports, mutates science, edits boards or manages credentials.

Tool inputs are closed transport models in `app/mcp/schemas.py` that mirror
`SeriesQuery`, `ResponsesQuery`, `TableQuery` and `TemplateBindings` field for field; a
unit test holds each mirror to its API model's JSON schema. Cross-field rules are not
duplicated: the API refuses and the refusal is returned. Outputs are the API's own
response bodies, unchanged, under the tool's structured content.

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

`create_draft_evidence` records the command in an in-process journal before sending it,
with the caller's `draft_key` as the API `Idempotency-Key`. The API's command receipt is
the durable record; the journal only remembers what was sent. If no response arrives the
tool returns `response_lost` and `get_operation(draft_key)` repeats the identical command,
so the API replays its receipt (`Command-Replayed: true`) and one key yields one board.
A `draft_key` reused with different bindings is refused locally while the first command is
outstanding or committed, and by the API as `409 idempotency_key_mismatch` otherwise.
A refused command releases its key so the agent can repair the bindings and resubmit.

After a process restart the journal is empty: `get_operation` answers
`unknown_operation` and the agent repeats `create_draft_evidence` with the same key, which
the API replays. There is no `GET /api/operations/{id}` in this build; when one exists the
recovery is a one-line change in `app/mcp/client.py`.

## Integration requirements recorded at lock

The adapter is built against the delegated-credential and template contracts while both
were in progress. Two things must hold for the draft path to work end to end, and neither
is the adapter's to change:

1. The delegated policy inventory (`backend/app/core/delegated_policy.py`) must classify
   the artifact, template and board operations. The adapter needs
   `GET /api/templates`, `GET /api/templates/{key}` (`templates:read`, either resource
   mode), `POST /api/templates/{key}/preview` (`templates:read`, workspace mode),
   `POST /api/templates/{key}/instantiate` (`templates:read` and `artifacts:draft`,
   workspace mode) and `GET /api/boards/{board_id}` (`artifacts:read`, workspace mode);
   every other artifact, board and template operation stays denied to delegated
   credentials in this release.
2. The authority CHECK constraints on `artifacts`, `artifact_versions`,
   `artifact_materialization_requests` and `boards` admit `credential_kind` of `session`,
   `api_key` or `development` only, while a delegated principal records `delegated`. Until
   a revision admits `credential_kind = 'delegated' AND principal_type = 'user' AND
   session_id IS NULL AND credential_expires_at IS NOT NULL`, and board attribution
   reports `agent` for that kind, a delegated instantiate cannot commit and the board
   read would report the draft as human-authored.

## Candidate integration (2026-09-07)

Both requirements above hold on the integration candidate, the second with a different
attribution decision than the one recorded at lock:

1. `delegated_policy.py` classifies every artifact, template and board operation
   (`delegated-credentials.md`, "Draft evidence"). The adapter's nine routes are all
   allowed with the scopes and resource modes this contract names; the candidate also
   opens artifact drafting and board creation and editing to a credential holding
   `artifacts:draft`, which the adapter does not call. The `ROUTES` table is unchanged.
2. Revision 0031 admits `credential_kind = 'delegated' AND principal_type = 'user' AND
   session_id IS NULL AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS
   NULL` in the five authority checks. A delegated draft is attributed to the human who
   minted the credential: `creator` and `author` carry that human's `principal_id`,
   `principal_type: "user"` and `credential_kind: "delegated"`, and `authorship` reads
   `human`, because `boards.md` derives authorship from `principal_type` alone. The
   adapter returns the board unchanged, so an agent's draft is distinguished from the
   scientist's own by `credential_kind`, not by `authorship`.

`tests/test_mcp_workflow.py` runs the whole draft workflow under a credential a
signed-in scientist minted, including an in-flight read withheld by a concurrent
revocation, the `private, no-store` header on every refusal, `409
idempotency_key_mismatch` on a reused key, and recovery through `get_operation`.

## Review amendments (2026-09-07)

Fixes from the P22 reviews (`handoffs/p22-mcp-review-{fable,codex}-20260906.md`). The nine
routes and eight tools are unchanged.

- **Template keys are bounded.** `template_key` is `TemplateKey` in `app/mcp/schemas.py`:
  one catalogue key of the shape `StarterTemplate.key` uses in
  `app/services/artifact_templates.py` (`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*:v[1-9][0-9]*$`,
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
- **Receipt before board.** `create_draft_evidence` and `get_operation` return `status`,
  `operation_id`, `receipt`, `board_id` and `human_link` from the receipt; the board read
  that follows is best effort: `board` on success, otherwise `board: null` and the refusal
  under `board_refusal`. A credential holding `templates:read` and `artifacts:draft`
  without `artifacts:read` still hands the agent the link.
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
  answers `unknown_operation`. The note above that a future `GET /api/operations/{id}` is
  "a one-line change in `app/mcp/client.py`" is withdrawn: `tools.py` changes too.
- **Draft keys.** Receipts are keyed per minting human, so the guide tells the agent to
  use a fresh UUID and never to share a key prefix between two agent processes acting for
  the same human.
- **Not changed.** A delegated draft stays `authorship: "human"` with
  `credential_kind: "delegated"`, per the candidate's board contract; cross-field
  validators stay on the API and their refusals are forwarded.
