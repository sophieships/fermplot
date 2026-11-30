# ADR-0011: One deployment serves one organization, and its workspaces are that organization's teams

## Problem

A deployment is one running copy of fermPlot with its own database. An organization is
the company or lab whose people sign in to it.

fermPlot separates private data by workspace:

- Directly owned product rows name their workspace. The database checks
  that linked rows are in one workspace.
- A scoped lookup for a workspace or object that the principal cannot see answers
  "not found".
- The runner reads the membership again inside the transaction of each change
  (ADR-0002).

Catalogs, roles, settings and user accounts are platform data. All workspaces of a
deployment share them.

No document said whether these protections must hold between teams of one organization
or between organizations that share one database. The second case needs more:

- platform data that one organization cannot change for another;
- a database rule on each row that refuses access to other organizations (row-level
  security), behind the checks of the application;
- limits on use for each organization.

No customer asked for the second case.

## Decision

- A deployment serves one organization. Its workspaces are teams of that organization.
  Platform data, platform admins and user accounts belong to the whole deployment.
- The workspace boundary stays. Its parts are the workspace columns, the database
  checks on linked rows, the "not found" answer and the membership check in the
  transaction.
- fermPlot does not add protection between organizations that do not trust each other.
  It has no row-level security, no platform data for each organization and no limits
  for each organization.
- A hosted service gives each organization its own deployment and database. The
  open-source code does not change for it.
- Each table that a workspace owns directly keeps its workspace column, so a database
  that several organizations share stays possible later.

Rule: `docs/contracts/workspace-ownership.md`, "Boundary".

## Rejected options

- **Prepare one shared database for many organizations now.** It needs row-level
  security, a level for the organization above the workspace, and platform data for each
  organization. That is work on every table and on every change to platform data, for
  customers who do not exist. One database for each organization gives the same
  separation without that work.
- **Remove the workspace columns.** One organization still has teams. Without the
  columns, a later move to a shared database would need a migration of each table that
  a workspace owns.

## What would show it wrong

- A plan to run one database for organizations that do not trust each other. Then the
  work rejected above starts, with row-level security on the tables that have a
  workspace column.

## Cost to reverse

Low for the private data: each table already has its workspace column, so a level for
the organization needs no migration of that data. High for the rest: row-level security
on each table, and a copy of the catalog and the settings for each organization. That
copy changes every read of the catalog and the settings.
