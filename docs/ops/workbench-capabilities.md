# Workbench capability gates

The API and workers read six server flags: `FEATURE_PLANNING_ENABLED`,
`FEATURE_RESPONSES_ENABLED`, `FEATURE_ARTIFACTS_ENABLED`, `FEATURE_REPORTS_ENABLED`,
`FEATURE_AGENT_ACCESS_ENABLED` and `FEATURE_SCREENING_ENABLED`. Each defaults to
`false` and accepts only `true` or `false` (case insensitive). Compose passes the
same values to both backend services. Restart both after changing deployment flags.

This build implements the planning gate. Enabling an unimplemented capability or
any capability without workspace enforcement refuses API startup and discovery.
Flags permit new work; they do not grant a workspace role or bypass object visibility.
Planning commands recheck the flag after live authority and visibility checks,
before either a new transaction result or an idempotent receipt replay is returned.
Disabled planning commands return `404` with `capability_unavailable`. Existing
study detail, activity and retained evidence stay readable under normal authorization.

`GET /api/capabilities` returns the current session's workspace ID, effective operation
names, implemented limits and schema digest. It uses `Cache-Control: private, no-store`.
Clients should hide unavailable write controls and refresh after identity or workspace
changes. A displayed capability is a UI hint: the command always checks current policy.
Workspace role determines operations; platform administrator status alone grants none.
Without a resolved active workspace, discovery withholds all operations and limits.

Keep every flag off until the corresponding release evidence is complete. Planning
preview environments may explicitly enable their gate on isolated synthetic data.
A flag change is not a scientific catalogue approval, storage allowance, restore proof
or authorization to perform a production rollout. Later capability implementations
extend this same discovery and admission service.
