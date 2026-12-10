# Workbench capability gates

Experiment planning and responses are available to users with the required workspace role.
Viewers can read both, technicians can upload into planned units, and scientists can
create experiments and author responses.

The API and workers read three server flags. `FEATURE_ARTIFACTS_ENABLED` controls
saved evidence commands. `FEATURE_REPORTS_ENABLED` controls commands to publish reports.
`FEATURE_AGENT_ACCESS_ENABLED` controls delegated access.

Each flag defaults to `false` and accepts only `true` or `false`, ignoring case.
fermPlot refuses API startup and discovery if a flag has an invalid value. Compose
passes the same values to the API and worker. Restart the affected services after
changing deployment flags.

`GET /api/capabilities` returns the current session's workspace ID, effective operation
names, implemented limits and schema digest. It uses `Cache-Control: private, no-store`.
Clients should hide unavailable write controls and refresh after identity or workspace
changes. A displayed capability is a UI hint: the command always checks current policy.
Workspace role determines operations; platform administrator status alone grants none.
Without a resolved active workspace, discovery withholds all operations and limits.

The alpha deployment enables all three flags. Its example workspaces hold synthetic data
and the pinned public workbook.
See [production deployment](deploy-production.md) and
[database bootstrap](empty-database-bootstrap.md). Response computation requires an
active pilot catalogue plan. Retaining results also requires an applied
retained-storage plan.
