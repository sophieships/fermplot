# Delegated Credentials

**Status:** Locked on 2026-09-06
**Scope:** `backend/app/core/delegated_credentials.py`, `backend/app/core/delegated_policy.py`,
`backend/app/api/endpoints/api_tokens.py`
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
`FOR SHARE` on its credential for the whole read, so writing last use to that row would
need the same row's exclusive lock and would deadlock two concurrent requests. The usage
row is written on its own connection, at most once per `DELEGATED_LAST_USE_INTERVAL_SECONDS`
(default 3600).

## Ceilings

A credential fixes, at issue time: the workspace, a role ceiling of at most `scientist`,
a scope set, an expiry of at most 90 days (30 by default), and a resource mode. Effective
authority is the intersection of the bearer's current active membership and role with all
of them, so a later promotion never raises an existing ceiling and a later demotion lowers
it immediately. A user holds at most 20 active credentials per workspace.

Resource mode `workspace` covers the workspace, including runs created later. Resource mode
`runs` fixes 1 to 12 explicit runs and never grows with study membership; the settings DTO
says so in `includes_future_study_runs`. Fixed-run grants are enforced in
`scope_workspace_query` and `get_scoped_object_or_404`, which narrow a `Run` query to the
allow-list, narrow any run-owned model by its `run_id`, and refuse with 403
`delegated_resource_denied` anything the allow-list cannot express by run lineage.

`X-Workspace-ID` remains the sole request workspace selector. The credential's workspace
does not resolve a missing selection for a bearer with several memberships; that caller
still receives `409 workspace_context_required`. A selection naming any other workspace is
the generic `404`.

## Dispatch

An `Authorization: Bearer fp_…` or `X-API-Key: fp_…` header selects delegated
authentication, ahead of any ambient cookie, legacy key or anonymous fallback, and never
falls back to them when it fails. When both headers are present and differ, and either
selects delegated authentication, the request is `400 ambiguous_credentials`; identical
values are accepted. Unknown, malformed, expired, revoked and inactive credentials share
`401 invalid_token` with a `Bearer` challenge. A request presenting no delegated credential
keeps the existing session and legacy behaviour unchanged.

Delegated authentication requires the workspace boundary: with `WORKSPACE_ENFORCEMENT_ENABLED`
off, a presented credential is `503 delegated_access_unavailable` rather than a wider grant.

Every delegated response carries `Cache-Control: private, no-store`, so a revoked credential
leaves no shared cached result behind it.

## Default-deny inventory

`ALLOWED_OPERATIONS` and `DENIED_OPERATIONS` in `backend/app/core/delegated_policy.py` are
the runtime inventory, keyed by the actual `METHOD path` of every exposed OpenAPI operation.
An operation absent from the inventory is denied at runtime and fails
`tests/test_delegated_credentials.py::test_every_openapi_operation_has_a_delegation_classification`,
so a new route can never become reachable by appearing in generated OpenAPI. Framework
documentation routes carry no API dependencies and are accounted for separately.

Refusals are distinct: `403 delegated_route_denied` for an operation outside the inventory's
allowances, `403 delegated_scope_denied` for a missing scope, `403 delegated_resource_denied`
for a resource mode the operation does not accept. Hidden objects stay a generic `404`.

These are the only operations open to a delegated credential:

| Operation | Scopes | Resource modes |
| --- | --- | --- |
| `GET /api/capabilities` | — | workspace, runs |
| `GET /api/experiments` | `experiments:read` | workspace |
| `GET /api/experiments/{experiment_id}` | `experiments:read` | workspace |
| `GET /api/experiments/{experiment_id}/matrix` | `experiments:read` | workspace |
| `GET /api/experiments/{experiment_id}/summary` | `experiments:read` | workspace |
| `GET /api/metrics` | `data:read` | workspace, runs |
| `GET /api/metrics/{code}` | `data:read` | workspace, runs |
| `GET /api/runs` | `data:read` | workspace, runs |
| `GET /api/runs/{run_id}` | `data:read` | workspace, runs |
| `POST /api/scientific-queries` | `data:read` | workspace, runs |
| `POST /api/scientific-queries/estimate` | `data:read` | workspace, runs |

The study modes of a scientific query resolve their selection from experiment membership,
which a fixed-run grant is defined never to follow, so a fixed-run credential receives
`403 delegated_resource_denied` for them and reaches only the series mode.

Credential management, publication, export enqueue, curation, ingestion, catalogue writes,
identity and membership administration, facets, summaries, raw export and audit reads are
denied to every delegated credential, whatever its scopes. A delegated credential cannot
mint a session: the whole `/api/auth` surface is denied, so no credential can exchange
itself for a cookie.

## Revocation and expiry

Both are checked live on every request; nothing about a credential is cached between
requests. The check reads the credential row `FOR SHARE` in the guard's own session, which
is not the request session an endpoint may commit, and holds it until the response is
built. Revocation takes the same row `FOR UPDATE`, so the two orders are decided by the
database: a request whose authority check completed before the revocation committed is a
legitimate earlier operation and finishes, and every request after it is `401 invalid_token`.
Revocation is idempotent and applies to every delegated path at once.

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
