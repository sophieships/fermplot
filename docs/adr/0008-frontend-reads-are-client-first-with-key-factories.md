# ADR-0008: Frontend reads are client-first TanStack Query with key factories

Date: 2026-10-24. Status: decided; the runs feature is converted on
`assess/31-run-slice` and the lint rule is scoped to it.

## Context

25 of 26 pages are Server Components that render a `'use client'` view; nothing prefetches
or hydrates on the server. All HTTP goes through one client (`src/lib/api/client.ts`) that
attaches `X-Workspace-ID` and the session, into endpoint modules whose responses a Zod
schema validates. Inside that uniform transport the cache was not uniform: 144 query-key
sites and one exported key factory (`experimentKeys`); `useRunDetail` fetched outside
TanStack Query with its own ETag memory and `BroadcastChannel`; run events, phases and
counts were keyed without the revision; writes minted and kept idempotency keys in five
different ways across features.

## Decision

- Every read is a TanStack Query whose key comes from a per-resource factory
  (`runKeys` in `src/features/runs/lib/query-keys.ts` is the shape) and whose response is
  validated by a schema in `lib/validation`. The revision that governs the data is a key
  segment (ADR-0001).
- The run record is a query keyed by run id, fetched by conditional GET on the cached ETag
  with `staleTime: 0` and refetch on focus; a newer `data_revision` installs itself in the
  cache, removes every run-data entry keyed by an older revision, and is broadcast to other
  tabs.
- Every write goes through `useReceiptCommand`, which mints the idempotency key, keeps it
  while the outcome is uncertain, and invalidates the keys the command names. Feature hooks
  such as `useRunCommand` wrap it with the feature's refusal copy; components do not call
  endpoint modules for writes.
- An ESLint rule refuses a literal `queryKey` array in `src/features/runs`; it widens to
  each feature as its factory lands.
- Server shells stay empty. The server never holds a workspace identity.

## Rejected alternatives

- **Server-first reads** (async Server Components calling the API). Two identity paths
  carry `X-Workspace-ID`, server renders at revision N can hydrate at N+1, and the demo
  session is cookie-based. First paint is not the product's constraint: it is an
  authenticated workspace tool with a five-minute `staleTime`.
- **Hybrid with `HydrationBoundary`.** Every page gains a server and a client data path for
  the same keys; the comparison page's 1.3 s is a backend join (ADR-0004) that hydration
  would not hide.

## What would show it wrong

- The dense run page's time to first data if the server could render it in 82 ms and the
  client path is visibly slower. Measure before converting a second feature.
- Stryker on the slice hooks and the endpoint module (the runner host, `incremental`), before
  and after: the hooks moved logic from components into testable modules, and the score is
  the check that the tests moved with it.
- A second feature whose keys cannot be expressed by a factory (a key that depends on
  component state that is not a resource identity). Then the rule is too strict for that
  feature, not wrong for the rest.

## Reversibility

High. The factories and the hook are additive; the lint rule is a config block.
