# Workbench capability gates

The API and workers read six server flags: `FEATURE_PLANNING_ENABLED`,
`FEATURE_RESPONSES_ENABLED`, `FEATURE_ARTIFACTS_ENABLED`, `FEATURE_REPORTS_ENABLED`,
`FEATURE_AGENT_ACCESS_ENABLED` and `FEATURE_SCREENING_ENABLED`. Each defaults to
`false` and accepts only `true` or `false` (case insensitive). Compose passes the
same six values to `backend`, `worker` and `response-runtime`. The optional
`export-worker` receives the reports flag. Restart every affected service after
changing deployment flags.

All six capabilities are implemented and any of them can be enabled. A value other
than `true` or `false`, or any enabled capability without workspace enforcement,
refuses API startup and discovery. Reports publish with the flag alone; PDF and HTML
export also needs the Compose `exports` profile
([export contract](../contracts/report-export.md)).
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

The alpha deployment enables all six on synthetic data
([deploy-production.md](deploy-production.md) section (d) and
[empty-database-bootstrap.md](empty-database-bootstrap.md)). Enabling responses also requires an applied
retained-storage plan and an active pilot catalogue plan; without them uploads and
recomputes refuse. A flag change is not a scientific catalogue approval, storage
allowance or restore proof.
