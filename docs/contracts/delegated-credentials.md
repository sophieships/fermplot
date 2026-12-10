# Delegated credentials

Security model, scope ceilings, revocation rules, and the test-checked allowlist for delegated API credentials. A delegated credential lets an external client (such as the local MCP adapter) act for one human in one workspace under a fixed ceiling. Every request intersects the credential's ceiling with the bearer's live workspace membership.

## Secret, storage, and liveness

- **Secret format:** `fp_` followed by 32 random bytes encoded as unpadded base64url. The server stores only the SHA-256 digest and a public 16-hex-character fingerprint (derived from the SHA-256 of the digest).
- **Show-once creation:** `POST /api/api-tokens` requires `Idempotency-Key`, but its command receipt never stores the secret; replaying the key returns metadata with `secret_available: false` and `secret: null`.
- **Liveness:** evaluated live on every request via `delegated_credential_live()` against PostgreSQL `statement_timestamp()` (unrevoked and `expires_at > now`). Nothing about a credential is cached between requests.
- **Last-use tracking:** recorded in `delegated_credential_usage` on a separate connection at most once per `DELEGATED_LAST_USE_INTERVAL_SECONDS` (default 3600), decided and stamped on the database clock to avoid `FOR SHARE` deadlocks on the credential row.

## Issuance, ceilings, and revocation

Management routes (`POST /api/api-tokens`, `GET /api/api-tokens`, `POST /api/api-tokens/{token_id}/revoke`) require a human session (`403 human_session_required` for delegated credentials or development personas) and are gated behind the `agent_access` capability (`404 capability_unavailable` when disabled).

- **Role floors:** minting requires `scientist`; listing and revoking one's own credentials require `viewer` so a demoted holder can always revoke their own keys.
- **Ceilings:** fixed at issuance — one workspace, `role_ceiling` at most `scientist`, closed scope set (exact parity with scopes required by `ALLOWED_OPERATIONS` across DB `CHECK`, enum, and DTO), expiry `≤ 90` days (default 30), and resource mode (`workspace` or `runs` fixing 1–12 explicit runs without following experiment membership). Effective authority is `min(live membership role, role_ceiling)`. Runs-mode grants are enforced in `scope_workspace_query` (`backend/app/core/authorization.py`), which refuses any query outside explicit run lineage with `403 delegated_resource_denied`.
- **Limits and budgets:** at most 20 active credentials per user per workspace (serialized by advisory lock); `GET /api/api-tokens` returns up to 100 rows ordered live-first. Rate limits key on the underlying human principal, so minting credentials adds no request budget.
- **Revocation:** permanent (never suspended). Losing authority revokes all affected credentials in the same transaction (`membership_revoked`, `user_deactivated`, `workspace_archived`). Holders (`revoked_by_holder`), workspace admins (`POST /api/workspace-api-tokens/{token_id}/revoke`, ungated by `agent_access`, `revoked_by_workspace_admin`), and platform admins (`POST /api/users/{user_id}/api-tokens/{token_id}/revoke`, `revoked_by_platform_admin`) can revoke credentials. Every create and revoke writes a workspace audit row without secrets, digests, or run IDs.

## Request dispatch and edge enforcement

`Authorization: Bearer fp_…` or `X-API-Key: fp_…` selects delegated authentication with zero fallback to cookies, legacy keys, or anonymous access. Every delegated response carries `Cache-Control: private, no-store`.

- While `agent_access` is off, any presented `fp_` token returns `401 invalid_token` before reading the credential table or writing usage.
- Invalid, malformed, expired, revoked, mismatched-header, or unclassified-route tokens return `401 invalid_token` (websockets close with code `1008`). Lock/statement timeouts return `503 delegated_authority_busy` with `Retry-After`.
- Edge middleware authenticates under `FOR SHARE` in a short session and releases the lock before running the handler. The per-route dependency re-checks the matched operation so middleware/router drift cannot open an operation. A second lock-free liveness check runs before sending the response so any credential revoked mid-request has its response withheld (`401 invalid_token`).
- `X-Workspace-ID` remains required when the bearer has multiple memberships (`409 workspace_context_required`); selecting a different workspace returns generic `404`.
- Authenticated policy refusals are distinct: `403 delegated_route_denied`, `403 delegated_scope_denied`, `403 delegated_resource_denied`, `403 delegated_study_not_planned`, `403 delegated_study_owner_fixed`, and `403 delegated_deferred_preparation_denied`.

## Default-deny operation inventory

`ALLOWED_OPERATIONS` in `backend/app/core/delegated_inventory.py` is default-deny and verified against OpenAPI and this table by `backend/tests/test_delegated_credentials.py`.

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
| `GET /api/experiments/{experiment_id}/treatments` | `experiments:read` | workspace |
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

- **Fixed-run query payloads:** On `POST /api/scientific-queries` and `POST /api/scientific-queries/estimate`, a `runs`-mode credential can execute `series` queries for its granted runs only; experiment-shaped `responses` and `table` payloads return `403 delegated_resource_denied` because their membership resolves through an experiment.
- **Draft evidence (`artifacts:draft`, technician floor, workspace mode):** synchronous only (`preparation: "async"` returns `403 delegated_deferred_preparation_denied`). Archival and report publication remain human-session only.
- **Experiment drafting (`experiments:draft`, scientist floor, workspace mode):** can create `planned` experiments (owner fixed to credential holder) and edit factors, design units, conditions, responses, and analysis plans only while status is `planned`. Lifecycle transitions, run assignments, previews, recomputes, and refreshes are denied.
- **Receipt attribution:** `command_receipts.delegated_credential_id` records the credential used (with `ON DELETE RESTRICT`), surfaced in experiment activity reads as `delegated_credential_name`.
