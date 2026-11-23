# ADR-0011: One deployment serves one organization, and its workspaces are that organization's teams

## Problem

A deployment is one running copy of fermPlot with its own database. An organization is
the company or lab whose people sign in to it.

fermPlot separates private data by workspace. Each table that a workspace owns directly
has a workspace column, and composite foreign keys keep linked rows in one workspace. A
workspace or object that the caller cannot see is a generic `404`. The runner reads the
membership again inside the write transaction. Metrics, units, roles, settings and user
accounts are platform data, and all workspaces of a deployment share them.

No document said whether these protections must hold between teams of one organization or
between organizations that share one database. The second case needs more: platform data
that one customer cannot change for another, row-level security behind the application
checks, and limits for each customer. No customer asked for it.

## Decision

- A deployment serves one organization. Its workspaces are teams of that organization.
  Platform data, platform admins and user accounts belong to the whole deployment.
- The workspace boundary stays: the workspace columns, the composite foreign keys and
  the lineage triggers, the generic `404` and the membership check in the transaction.
- fermPlot does not add protection against organizations that do not trust each other.
  It uses no row-level security, no platform data for each customer and no limits for
  each customer.
- A hosted service gives each customer its own deployment and database. The open-source
  code does not change for it.
- Each table that a workspace owns directly keeps its workspace column, so a database
  shared by several customers stays possible later.

Rule: `docs/contracts/workspace-ownership.md`, "Boundary".

## Rejected options

- **Prepare one shared database for many customers now.** It needs row-level security,
  a customer level above the workspace, and platform data for each customer. That is work
  on every table and every platform write for customers who do not exist. One database
  for each customer gives the same separation without it.
- **Remove the workspace columns.** One organization still has teams. Without the workspace
  column, a shared database would need a migration of each table that a workspace owns.

## What would show it wrong

- A plan to run one database for customers who do not trust each other. Then the work
  rejected above starts, with row-level security on the tables that have a workspace
  column.

## Cost to reverse

Low toward more separation. The workspace columns and the composite foreign keys stay,
so a customer level needs no migration of the private data. Platform data is the
expensive part: a copy of the catalog and the settings for each customer changes every
read of them.
