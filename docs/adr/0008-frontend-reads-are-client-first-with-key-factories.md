# ADR-0008: Frontend reads are client-first TanStack Query with key factories

Date: 2026-10-24. Status: decided; the runs feature was converted in PR #1485, with the
lint rule scoped to `src/features/runs`.

## Context

A **Server Component** renders on the server and ships HTML. A **Client Component** is
rendered once on the server, then runs in the browser, where it can hold state and fetch
data. On the date, 25 of 26 pages were Server Components that rendered one `'use client'`
view; nothing fetched data on the server for the browser to reuse.
All HTTP went through one client (`src/lib/api/client.ts`) that attaches `X-Workspace-ID`
and the session, into endpoint modules whose responses a Zod schema validates.

Inside that uniform transport the cache was not uniform. A **query key** is the array that
names one cached read in TanStack Query; a **key factory** is one function per resource
that builds those arrays. There were 144 query-key sites and one exported factory,
`experimentKeys`. The run detail hook fetched outside TanStack Query with its own ETag
memory and `BroadcastChannel`. Run events, phases and counts were keyed without the
revision. Writes minted and kept idempotency keys in five different ways across features.

## Decision

- Every read is a TanStack Query whose key comes from a per-resource factory (`runKeys` in
  `src/features/runs/lib/query-keys.ts` is the shape) and whose response is validated by a
  schema in `lib/validation`. The revision that governs the data is a key segment
  (ADR-0001).
- The run record is a query keyed by run id, fetched by conditional GET on the cached ETag
  with `staleTime: 0` and refetch on focus. A newer `data_revision` installs itself in the
  cache, removes every run-data entry keyed by an older revision, and is broadcast to other
  tabs.
- Every write goes through `useReceiptCommand`. It mints the idempotency key, keeps it
  while the outcome is uncertain, and invalidates the keys the command names. Feature hooks
  such as `useRunCommand` wrap it with the feature's own wording for a refused write.
  Components do not call endpoint modules for writes.
- An ESLint rule refuses a literal `queryKey` array in `src/features/runs`. It widens to
  each feature as its factory lands.
- The Server Component of a page renders only the shell around the client view. The
  server never holds a workspace identity.

## Rejected alternatives

- **Server-first reads**, with async Server Components calling the API. Two identity paths
  would carry `X-Workspace-ID`. A server render at revision N could hydrate at N+1. The demo
  session is cookie-based. First paint is not the product's constraint: it is an
  authenticated workspace tool with a five-minute `staleTime`.
- **Hybrid with `HydrationBoundary`.** Every page gains a server and a client data path for
  the same keys. The comparison page's 1.3 s is a backend join (ADR-0004) that hydration
  would not hide.

## What would show it wrong

- A server render of the dense run page that shows data in 82 ms while the client path is
  visibly slower. Measure before converting a second feature.
- The frontend mutation scores before and after, in
  `docs/evidence/2026-10-24-mutation-scores-run-slice.md`. The hooks moved logic from
  components into testable modules, and the score is the check that the tests moved with it.
- A second feature whose keys cannot be expressed by a factory: a key that depends on
  component state that is not a resource identity. Then the rule is too strict for that
  feature, not wrong for the rest.

## Reversibility

High. The factories and the hook are additive; the lint rule is a config block.
