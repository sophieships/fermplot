# ADR-0011: One organisation per deployment

Date: 2026-11-09. Status: decided (#1979).

## Context

A **deployment** is one running copy of fermPlot with its own PostgreSQL database. An
**organisation** is the company or lab that runs it and whose people sign in to it. A
**tenant**, in the sense this ADR rejects, is an organisation that shares a deployment
with other organisations and does not trust them.

fermPlot already separates data by workspace (`docs/contracts/workspace-ownership.md`).
Every table a workspace owns directly has a `workspace_id` column that is never null, composite
foreign keys on (id, `workspace_id`) keep linked rows in one workspace, a workspace or
object the caller cannot see answers a generic `404`, and the workspace runner re-reads
membership inside the write transaction. Metrics, units, roles, settings and user accounts
are platform data, global to the deployment. PostgreSQL row-level security is not used.

The open question was whether these protections are meant to hold between teams of one
organisation or between organisations that share a database. The second needs more:
platform data that one customer may not change for another, row-level security as a
second line behind the application, and per-tenant limits. Nothing in the product asked
for it, and the one running deployment, alpha, serves one organisation's synthetic data.

## Decision

- A deployment serves one organisation. Its workspaces are teams inside that
  organisation. Platform data, platform admins and user accounts belong to the
  organisation as a whole.
- The workspace boundary stays as it is: the `workspace_id` columns, the composite
  foreign keys and lineage triggers in the database, the generic `404` and the live
  membership check are kept.
- Protections against mutually hostile tenants are not extended. Row-level security,
  per-tenant platform data and per-tenant resource limits are not built.
- A hosted service runs one database per customer. That needs no change to the
  open-source core: each customer is one deployment.
- A pooled database shared by several customers stays reachable, because every directly
  owned table keeps its workspace column and the composite foreign keys still hold.

## Rejected alternatives

- **Harden for pooled multi-tenancy now.** Row-level security on every owned table, a
  tenant above the workspace, and per-tenant platform data. It costs work on every table
  and every global write for customers who do not exist, and one database per customer
  gives the same isolation with none of it.
- **Drop the workspace columns.** One organisation per deployment does not make teams
  unnecessary, and removing the owner column would close the route to a pooled database
  for good.

## What would show it wrong

- A concrete plan to run one shared database for customers who do not trust each other.
  Then the hardening rejected above is the work, starting with row-level security on the
  tables that carry `workspace_id`.

## Reversibility

High in the direction of more isolation. The owner columns and composite foreign keys are
kept, so a pooled database adds a tenant layer above them without a data migration of the
owned tables. Platform data is the expensive part: metrics, units and settings are
global, and making them per-tenant reaches every catalogue read.
