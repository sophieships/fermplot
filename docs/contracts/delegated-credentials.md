# Delegated Credentials

**Status:** Locked on 2026-09-06
**Scope:** `backend/app/core/delegated_credentials.py`, `backend/app/core/delegated_inventory.py`,
`backend/app/core/delegated_policy.py`, `backend/app/api/endpoints/api_tokens.py`
**Related:** `docs/contracts/workspace-ownership.md`, `docs/contracts/scientific-workbench.md`

A delegated credential lets a narrow external client act for one human, in one workspace,
under a ceiling fixed when the credential was minted. It is never an identity of its own
and never carries authority: every request intersects the stored ceiling with the bearer's
live membership.

## Secret and storage

The secret is `fp_` followed by 32 random bytes as unpadded base64url. The server stores
the SHA-256 digest of that string and a fingerprint, which is the first 16 hex characters
of the SHA-256 of the digest. The fingerprint is public: it labels a credential in the
settings list and names it in queued work. Nothing else derived from the secret is stored,
and the secret appears in exactly one response body.

Creation is the show-once exception to receipt replay. `POST /api/api-tokens` requires an
idempotency key, but its command receipt references only the credential row. Replaying the
key returns the same metadata with `secret_available: false` and a null `secret`. A lost
create response is recovered by listing and revoking the unused credential and minting
another, never by replaying a retained secret.

Last use lives in `delegated_credential_usage`, not on the credential row. A request holds
`FOR SHARE` on its credential while it resolves, so writing last use to that row would need
the same row's exclusive lock and would deadlock two concurrent requests. The usage row is
written on its own connection, at most once per `DELEGATED_LAST_USE_INTERVAL_SECONDS`
(default 3600).

## Who may mint

Creation, listing and revocation require a human session — `credential_type == "session"` —
holding at least the `scientist` role in the active workspace. A viewer or technician is
`403 workspace_permission_denied`; a service key, another delegated credential, and the
development persona `AUTH_MODE=disabled` resolves are `403 human_session_required`, because
none of them is a person who can be held to the delegation. Minting is delegating authority,
not reading it, so it is not a viewer's act.

That boundary also removes the runtime comparison of the requested ceiling against the
issuer's role: the highest ceiling a credential may carry is `scientist` and the lowest role
that may mint one is `scientist`, so no reachable request can ask for more than its issuer
holds. `tests/test_delegated_credentials.py` pins the two vocabularies against each other.

The whole credential surface requires the workspace boundary: with
`WORKSPACE_ENFORCEMENT_ENABLED` off, management answers `503 delegated_access_unavailable`,
so no credential is minted that the boundary could not govern.

## Ceilings

A credential fixes, at issue time: the workspace, a role ceiling of at most `scientist`,
a scope set, an expiry of at most 90 days (30 by default), and a resource mode. The scope
vocabulary is exactly the set of scopes some allowed operation requires, in the database
CHECK, the enum and the request DTO alike, so no credential can carry a word that opens
nothing. Effective
authority is the intersection of the bearer's current active membership and role with all
of them, so a later promotion never raises an existing ceiling and a later demotion lowers
it immediately. The command's final authority check compares the operation's minimum role
against `min(live membership, role_ceiling)`, so a command whose minimum role sits above the
ceiling is refused even when the bearer's own role clears it.

A user holds at most 20 active credentials per workspace, and issuance for one bearer in one
workspace is serialized on its own advisory lock: counting the active credentials and
inserting the new one are separate statements, so two requests carrying different idempotency
keys would otherwise both take the last free slot. Revoked and expired rows are kept, so
`GET /api/api-tokens` answers a bounded page of 100 ordered live-first, where live means
unexpired *and* unrevoked: every credential that can still authenticate is on the page, and
only history is truncated.

Resource mode `workspace` covers the workspace, including runs created later. Resource mode
`runs` fixes 1 to 12 explicit runs and never grows with experiment membership; the settings DTO
says so in `includes_future_study_runs`. Fixed-run grants are enforced in
`scope_workspace_query`, which narrows a `Run` query to the
allow-list, narrows any run-owned model by its `run_id`, and refuses with 403
`delegated_resource_denied` anything the allow-list cannot express by run lineage.

`X-Workspace-ID` remains the sole request workspace selector. The credential's workspace
does not resolve a missing selection for a bearer with several memberships; that caller
still receives `409 workspace_context_required`. A selection naming any other workspace is
the generic `404`.

## Dispatch

An `Authorization: Bearer fp_…` or `X-API-Key: fp_…` header selects delegated
authentication, ahead of any ambient cookie, legacy key or anonymous fallback, and never
falls back to them when it fails. A request presenting no delegated credential keeps the
existing session and legacy behaviour unchanged.

`DelegatedPolicyMiddleware` settles the request at the edge, before FastAPI decodes a
body: it resolves the same first-full-match the router will resolve, authenticates the
credential, and applies the route, scope and resource ceilings. An unusable credential
therefore never reaches request validation and no refusal echoes the caller's own input.
The dependency the application inserts into every `APIRoute` re-checks the operation the
router actually matched against the principal the edge left behind, and refuses a
presented credential that carries no such principal, so a divergence between the two
route matches opens nothing.

There is one shared refusal, `401 invalid_token` with a `Bearer` challenge, and it covers
every way a request can fail to present a usable credential: unknown, malformed, expired,
revoked and inactive secrets; two credential headers that differ, whichever of them looks
delegated; and a secret presented anywhere the API inventory does not classify — a
framework documentation route, an unknown path, a method no route serves. A websocket
handshake carrying one is closed with policy-violation code 1008; the application defines
no websocket route and the edge does not depend on that staying true. Only a credential
that authenticated can be told anything more specific, and what it is told is a 403 or a
404 from the sections below.

Delegated authentication requires the workspace boundary: with `WORKSPACE_ENFORCEMENT_ENABLED`
off, a presented credential is `503 delegated_access_unavailable` rather than a wider grant.

Every delegated response carries `Cache-Control: private, no-store`, refusals included, so
a revoked credential leaves no shared cached result behind it.

## Default-deny inventory

`ALLOWED_OPERATIONS` and `DENIED_OPERATIONS` in `backend/app/core/delegated_inventory.py` are
the runtime inventory, keyed by the actual `METHOD path` of every exposed OpenAPI operation.
An operation absent from the inventory is denied at runtime and fails
`tests/test_delegated_credentials.py::test_every_openapi_operation_has_a_delegation_classification`,
so a new route can never become reachable by appearing in generated OpenAPI. Framework
documentation routes carry no API dependencies and are accounted for separately.

Refusals are distinct: `403 delegated_route_denied` for an operation outside the inventory's
allowances, `403 delegated_scope_denied` for a missing scope, `403 delegated_resource_denied`
for a resource mode the operation does not accept, `403 delegated_study_not_planned` for an
allowed edit to an experiment that has left `planned`. Hidden objects stay a generic `404`.

These are the only operations open to a delegated credential:

| Operation | Scopes | Resource modes |
| --- | --- | --- |
| `GET /api/artifact-kinds` | — | workspace, runs |
| `GET /api/artifact-materializations/{materialization_id}` | `artifacts:read` | workspace |
| `GET /api/artifacts` | `artifacts:read` | workspace |
| `POST /api/artifacts` | `artifacts:draft` | workspace |
| `POST /api/artifacts/preview` | `artifacts:draft` | workspace |
| `GET /api/artifacts/{artifact_id}` | `artifacts:read` | workspace |
| `POST /api/artifacts/{artifact_id}/refresh` | `artifacts:draft` | workspace |
| `GET /api/artifacts/{artifact_id}/versions` | `artifacts:read` | workspace |
| `POST /api/artifacts/{artifact_id}/versions` | `artifacts:draft` | workspace |
| `GET /api/boards` | `artifacts:read` | workspace |
| `POST /api/boards` | `artifacts:draft` | workspace |
| `GET /api/boards/{board_id}` | `artifacts:read` | workspace |
| `PUT /api/boards/{board_id}` | `artifacts:draft` | workspace |
| `GET /api/capabilities` | — | workspace, runs |
| `GET /api/experiments` | `experiments:read` | workspace |
| `POST /api/experiments` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}` | `experiments:read` | workspace |
| `GET /api/experiments/{experiment_id}/analysis-plan` | `experiments:read` | workspace |
| `PUT /api/experiments/{experiment_id}/analysis-plan` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}/conditions` | `experiments:read` | workspace |
| `PUT /api/experiments/{experiment_id}/conditions` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}/design-units` | `experiments:read` | workspace |
| `PUT /api/experiments/{experiment_id}/design-units` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}/factors` | `experiments:read` | workspace |
| `PUT /api/experiments/{experiment_id}/factors` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}/matrix` | `experiments:read` | workspace |
| `GET /api/experiments/{experiment_id}/responses` | `experiments:read` | workspace |
| `PUT /api/experiments/{experiment_id}/responses` | `experiments:draft` | workspace |
| `GET /api/experiments/{experiment_id}/summary` | `experiments:read` | workspace |
| `GET /api/metrics` | `data:read` | workspace, runs |
| `GET /api/metrics/{code}` | `data:read` | workspace, runs |
| `GET /api/event-kinds` | `data:read` | workspace, runs |
| `GET /api/operation-modes` | `data:read` | workspace, runs |
| `GET /api/organisms` | `data:read` | workspace, runs |
| `GET /api/organisms/{organism_code}` | `data:read` | workspace, runs |
| `GET /api/organisms/{organism_code}/dry-weight-factors` | `data:read` | workspace, runs |
| `GET /api/runs` | `data:read` | workspace, runs |
| `GET /api/runs/{run_id}` | `data:read` | workspace, runs |
| `GET /api/species` | `data:read` | workspace, runs |
| `POST /api/scientific-queries` | `data:read` | workspace, runs |
| `POST /api/scientific-queries/estimate` | `data:read` | workspace, runs |
| `GET /api/templates` | `templates:read` | workspace, runs |
| `GET /api/templates/{key}` | `templates:read` | workspace, runs |
| `POST /api/templates/{key}/instantiate` | `artifacts:draft`, `templates:read` | workspace |
| `POST /api/templates/{key}/preview` | `templates:read` | workspace |

The experiment modes of a scientific query resolve their selection from experiment membership,
which a fixed-run grant is defined never to follow, so a fixed-run credential receives
`403 delegated_resource_denied` for them and reaches only the series mode.

Credential management, publication, export enqueue, curation, ingestion, catalogue writes,
identity and membership administration, facets, summaries, raw export and audit reads are
denied to every delegated credential, whatever its scopes. So is every experiment write that
"Experiment drafting" does not open. A delegated credential cannot
mint a session: the whole `/api/auth` surface is denied, so no credential can exchange
itself for a cookie.

## Draft evidence

The artifact kind catalogue is a build constant: it names no workspace row and reads the
same for every credential, so `GET /api/artifact-kinds` needs no scope and either resource
mode, as `GET /api/capabilities` does. Template discovery is code-owned in the same way,
so `GET /api/templates` and `GET /api/templates/{key}` are open to either mode under
`templates:read`.

Everything that touches a workspace row is workspace mode only. A fixed-run grant is
defined never to follow experiment membership, and neither an artifact's frozen input vector
nor a board's dependency chain is expressed as a run allow-list: an artifact binds runs
through its kind's preparation and a board is authorized whole or hidden whole. A fixed-run
credential therefore receives `403 delegated_resource_denied` for every artifact, board and
template command and for every saved-evidence read.

`artifacts:read` opens the saved graph for reading: the artifact list and detail, its
version list, and one materialization's payload. `artifacts:draft` opens the drafting loop:
preview an unsaved definition, create an artifact, publish a further version, refresh the
head against current inputs, instantiate a starter template, and create or edit a board.
Its ceiling is at least `technician`, so a viewer's credential cannot hold it.

Deferred preparation is closed to a delegated credential. `preparation: "async"` on create,
version or refresh is `403 delegated_deferred_preparation_denied`, because the initiating
authority a queued command stores carries the credential kind and its expiry but no
credential identity: `restore_initiating_authority` cannot hand the worker back the grant
publication must still hold, so every deferred publication under a delegation would report
`authority_revoked` however live the credential is. A delegated draft is prepared and
committed inside the request that presented the secret.

Archive stays session-only, for artifacts and for boards. So do a materialization request's
status reads and its cancellation, which no delegated credential can own while deferred
preparation is closed.

## Experiment drafting

`experiments:draft` lets a credential draft a designed experiment while the experiment is `planned`.
A person reviews the draft in the app and moves it forward; no credential does.

The scope opens six commands, workspace mode only:

- `POST /api/experiments`, which always creates a `planned` experiment. The request body
  carries no status, so there is nothing else to ask for. A delegated credential may set
  every create field except `owner_membership_id`, `predecessor_id` included: naming the
  experiment a draft follows is part of designing it. The draft's owner is the credential
  holder's membership; a body that names any owner is `403 delegated_study_owner_fixed`
  and nothing is created (`create_experiment`, `backend/app/services/experiments.py`).
- `PUT …/factors`, `PUT …/design-units`, `PUT …/conditions`, `PUT …/responses`, and
  `PUT …/analysis-plan`.

Each `PUT` handler takes the experiment row `FOR UPDATE` inside its command transaction and
then reads the status (`assert_delegated_draft`, `backend/app/services/experiments.py`).
A delegated credential editing an experiment that is not `planned` is
`403 delegated_study_not_planned` and nothing is written, whatever the `If-Match` header
says. Every lifecycle move updates the same row, so a person's transition and a
credential's edit run one after the other: the edit that runs second reads the status the
transition committed. The holder's own session edits an `active` experiment as before. An experiment
the caller cannot see stays the generic `404`.

Every command the scope opens has the `scientist` floor, so a credential carries
`experiments:draft` only with a `scientist` ceiling; any lower ceiling is refused when
the credential is minted.

`experiments:read` opens the four design reads beside the detail, matrix and summary it
already opened: `GET …/factors`, `GET …/design-units`, `GET …/conditions` and
`GET …/responses`. They return the authored design the matrix is prepared from. Beyond
the matrix they return retired items, and the conditions read returns each assignment's
author name (`actor`) and `actor_principal_id`. The scope also opens `GET …/analysis-plan`
with revision history. A credential holding only `experiments:draft` writes a draft
without reading it back. Each receipt carries the experiment's new `ETag` for the next
`If-Match`.

These experiment operations stay denied to every delegated credential, whatever its scopes:

- every `POST …/transitions`, the completion snapshots, `PATCH /api/experiments/{id}`,
  duplicate, move-runs and the reference-run writes;
- `POST …/runs` and `POST …/runs/{run_id}/unassign`. Assigning the first run to a
  `planned` experiment starts it, which is a lifecycle move and stays with a person;
- `POST …/responses/preview`, recompute and refresh. A preview runs on a worker thread
  that restores the initiating authority, and that authority carries no credential
  identity, for the reason "Draft evidence" gives for deferred preparation.

## Receipts name the credential

`command_receipts.delegated_credential_id` names the credential the principal acted
through, for every command the shared executor commits: experiment drafts, artifacts, boards
and template instantiation alike. It is null for a session or a service key. The foreign
key includes the workspace, so a receipt names only a credential of its own workspace, and
it is `ON DELETE RESTRICT`: a credential is revoked, never deleted. An experiment change row
names its receipt (`experiment_changes.receipt_id`).
`GET /api/experiments/{id}/activity` follows that join and returns each change's
`delegated_credential_name`, or null when no credential made it; the experiment view shows it. The join matches the receipt and the credential on the reading workspace
as well, and the read is workspace-scoped, so a credential's name never reaches another
workspace.

## Revocation and expiry

Every instant a credential is judged against is the database's, not an application host's.
Issuance stamps `now()` from the session that writes the row, dispatch compares `expires_at`
against `now()` in the transaction that share-locks it, a command's final check reads the
locked row against `now()` in its own transaction, and the settings status is derived the
same way, so two application hosts cannot disagree about whether a credential is live and a
host lagging the database cannot admit a lapsed one. The human-session path still compares
its own expiry against the application host's clock; that is inherited and out of scope
here.

Both are checked live on every request; nothing about a credential is cached between
requests. The edge reads the credential row `FOR SHARE` in its own session — not the
request session an endpoint may commit — and closes that session before the endpoint runs,
so neither the lock nor the pool connection outlives the authorization decision. Revocation
takes the same row `FOR UPDATE`.

Releasing that lock leaves a window: a read can authenticate, park inside its query while
the holder revokes and commits, and then finish. The response is therefore withheld rather
than delivered. After the endpoint has produced its response and before that response is
sent, the credential is read once more, on a short session that takes no lock; a credential
that is revoked, expired or gone answers the shared `401 invalid_token` and the endpoint's
body is discarded unsent. Holding the share lock across the endpoint instead would park a
pool connection behind every slow read, which is why the lock is released and the response
is re-authorized. The same rule applies to a command whose write already committed: the
receipt is withheld, because the credential that would fetch it again is revoked. Both sides set `lock_timeout` and `statement_timeout`, and
a wait past the ceiling is `503 delegated_authority_busy` with `Retry-After` rather than an
unbounded queue. A delegated command re-reads and re-locks the credential inside its own
transaction, at the same step of the document-01 lock order where a human session locks its
session row, so a revocation racing a command waits for that commit instead of landing
inside it. Revocation is idempotent and applies to every delegated path at once.

## Budgets

`app/core/rate_limit.py` keys every authenticated request on the resolved principal rather
than on the credential or the peer address. A human session and every delegated credential
that human holds therefore draw on one budget, and minting or rotating credentials adds no
capacity.

## Audit

Credential creation and revocation each write one workspace-scoped `audit_logs` row with
target type `delegated_credential`. The payload carries the fingerprint, name, ceiling,
resource mode, scope list, run count, status and expiry. It never carries the secret, the
stored digest or the fixed run identifiers.

## Capability gate amendment (2026-09-06)

The whole delegated surface is a workbench capability, `agent_access`, default-off like
the others and unreachable on a deployment until `FEATURE_AGENT_ACCESS_ENABLED=true`.

Management — `GET /api/api-tokens`, `POST /api/api-tokens` and
`POST /api/api-tokens/{token_id}/revoke` — checks the capability after authorization, in
the order the artifact command routes use: a viewer is still `403 workspace_permission_denied`
and a service key still `403 human_session_required`; a scientist on a deployment where the
capability is off is `404 capability_unavailable` with `"capability": "agent_access"`.
Listing is gated with minting and revocation because nothing a scientist may act on exists
there until the capability is on. Minting runs through the shared command executor with
`agent_access` as its capability, so the flag is checked again inside the command
transaction, after live authority, before the receipt is read or written.

Dispatch consults the same flag before the credential table is read. While `agent_access`
is off, a presented secret, live or not, is the shared `401 invalid_token` with the `Bearer`
challenge and `Cache-Control: private, no-store`, indistinguishable from an unknown secret,
and takes no share lock and writes no last-use mark. Refusing ahead of the lookup, rather
than after it, is what makes the no-write guarantee structural rather than a matter of
skipping one statement.

`GET /api/capabilities` projects `agent_access` as an operations-bearing family:
`agent_access.mint`, `agent_access.list` and `agent_access.revoke`, each with the scientist
floor, listed only while the capability is enabled for a ready workspace.

## Unconditional workspace boundary (2026-10-12)

Workspace enforcement is no longer a deployment setting: the boundary is always active. The
management surface and delegated authentication therefore always run inside it, and the
`503 delegated_access_unavailable` refusals described above for a deployment with the
boundary off no longer exist.

## Revocation through the command executor (2026-10-25)

`POST /api/api-tokens/{token_id}/revoke` runs through the shared command executor, as
minting does, with `agent_access` as its capability and the `scientist` floor. Admission is
unchanged. Inside the command transaction the executor checks live authority and the flag
again, then commits the revocation, its audit row and its receipt together; a membership
removed after admission is the generic `404 not_found` and nothing is written.

The receipt is keyed by the credential id, so the route takes no `Idempotency-Key`. A repeat
answers `200` with `Command-Replayed: true` and the same summary, read again from the
credential row under the command budget, and writes no second audit row or receipt. A first
revocation of a credential that is already revoked is a success: it retains a `200` receipt
and writes no audit row.

This changes the revocation side of the wait ceiling in "Revocation and expiry". Revocation
waits for the credential row, and for every other lock it needs, under the command lock
timeout and budget (`COMMAND_LOCK_TIMEOUT_MS`, `COMMAND_STATEMENT_TIMEOUT_MS`). A wait past
either is `409 command_busy` with `Retry-After: 1`, and nothing is written. Dispatch keeps its
own ceiling and `503 delegated_authority_busy`.

## Holder floor for listing and revocation (2026-10-25)

This changes the floor in "Who may mint" and in the capability gate amendment for listing
and revocation only. `GET /api/api-tokens` and `POST /api/api-tokens/{token_id}/revoke`
admit a human session holding any role in the active workspace, and the revocation command
runs with the `viewer` floor. Minting keeps the `scientist` floor: a viewer or technician is
`403 workspace_permission_denied` on `POST /api/api-tokens`. A service key, another
delegated credential and the development persona are still `403 human_session_required` on
all three routes.

Both routes act only on the caller's own credentials, so the lower floor exposes or removes
nothing beyond the caller's own delegation. A holder demoted below scientist keeps a
credential that works at its clamped ceiling, and can list it and revoke it without asking an
admin to remove their membership. Another holder's credential stays the generic
`404 not_found`.

`GET /api/capabilities` lists `agent_access.list` and `agent_access.revoke` with the
`viewer` floor, and `agent_access.mint` with the `scientist` floor.

## Lost authority revokes, and admins revoke (2026-11-06)

This changes "Revocation and expiry", "Audit" and the holder-only revocation of the
2026-10-25 sections. A credential whose holder loses the authority it borrows is revoked,
not suspended: restoring that authority later does not bring the credential back. A
role change is not a loss of authority and revokes nothing, because the credential
already works at `min(live membership, role_ceiling)`.

Each writer that ends authority revokes, in its own transaction, every unrevoked
credential that authority covered, and records why in `revoked_reason`:

- `DELETE /api/users/{user_id}/memberships/{workspace_id}` revokes the account's
  credentials in that workspace, `membership_revoked`;
- `PATCH /api/users/{user_id}` with `is_active: false` revokes the account's credentials
  in every workspace, `user_deactivated`;
- `python -m app.db.ensure_demo_user --deactivate` revokes the demo account's
  credentials, `user_deactivated`;
- corpus replacement (`retire_for_replacement`, `app/db/corpus/replace.py`) revokes every
  credential in the retired workspace, `workspace_archived`.

Revision `revoke_suspended_20261106_01` revoked the credentials already suspended when it
ran, with `workspace_archived` or `workspace_quarantined`, `user_deactivated` or
`membership_revoked`.

A workspace admin revokes any credential in the active workspace with
`POST /api/workspace-api-tokens/{token_id}/revoke`. It runs through the shared command
executor as `delegated_credential.admin_revoke` with the `admin` floor, any principal that
holds that role, and a receipt keyed by the credential id, so a repeat replays the first
answer. It is not gated on `agent_access`: a credential an admin could not revoke while
the capability is off would authenticate again once it is on. A member below admin is
`403 workspace_permission_denied`; a credential in another workspace or no credential at
all is the generic `404 not_found`; a workspace the caller cannot see is
`404 workspace_not_found`. The reason is `revoked_by_workspace_admin`.

A platform admin revokes any credential with
`POST /api/users/{user_id}/api-tokens/{token_id}/revoke`, on the platform command rule
with the user administration serializer and no receipt. A credential the account does not
hold is `404 not_found`; a repeat answers `200` with the revoked credential and writes no
audit row. The reason is `revoked_by_platform_admin`. The holder's own revocation keeps
`revoked_by_holder`.

Every revocation writes the one audit row "Audit" describes, scoped to the credential's
workspace, with the actor that ended the authority, and its `after` payload also carries
`revoked_reason`. Both admin routes are denied to every delegated credential.
`GET /api/capabilities` does not project them.

A delegated command, minting included, share-locks the workspace and the account before
its credential and membership. Each authority writer first locks the workspace or the
holder's account `FOR UPDATE`, which waits for a mint already past its authority check to
commit and refuses any later one, then revokes, then changes the membership row. A
credential minted while its authority is being removed is therefore revoked with the
rest, and the revocation never deadlocks against a running command.

## One liveness predicate (2026-11-07)

This changes "Revocation and expiry". Whether a delegated credential is live is decided by
one SQL predicate, `delegated_credential_live()` in `app/core/delegated_credentials.py`:
the row is unrevoked and its `expires_at` is after `statement_timestamp()`. Losing the
authority a credential borrows revokes it, so an unrevoked row is also one whose holder and
workspace still stand behind it. `delegated_credential_is_live()` applies the predicate to
one credential, optionally bound to its holder and workspace and share-locked.

Every check uses it: dispatch at the edge, the response recheck, the share-locked check
inside a command, the final check before a command commits, the settings status, the
live-first ordering of the list, and the active count that caps issuance. The final check
reads the credential row on the database clock, not the expiry the edge copied onto the
principal against the application host's clock.

The instant is the statement's, not the transaction's `now()`, so the final check refuses
a delegation that expired while its command ran: the command answers
`401 credential_revoked` and commits nothing. Issuance and revocation still stamp the
transaction's `now()`.

## Closed revocation reasons (2026-11-07)

`delegated_credentials.revoked_reason` is one of `CredentialRevocationReason`
(`app/models/delegation.py`), and a CHECK refuses any other value: `revoked_by_holder`,
`revoked_by_workspace_admin`, `revoked_by_platform_admin`, `membership_revoked`,
`user_deactivated`, `workspace_archived` and `workspace_quarantined`. No writer records
`workspace_quarantined`; revision `revoke_suspended_20261106_01` did, and the rows it
wrote stay valid.

## Last-use mark on the database clock (2026-11-08)

Decided for #1907 under ADR-0010. Whether a credential's last-use mark is due, and the
mark itself, are both decided in SQL on the database clock (`statement_timestamp()`): a
mark is due when none exists or the stored one is older than the write interval measured
from the database, and the upsert writes the database time under the same condition. The
application host's clock decides neither.
