# ADR-0008: The browser fetches all data, and a key factory adds the data revision to each key

## Problem

Almost every page was a Server Component that rendered one client view. The server
fetched no data for the browser. All requests already went through one HTTP client, and
a schema validated each response.

The cache was not uniform. The code built its cache keys in many places, and only one
resource had a key factory. The run record was fetched outside TanStack Query, the cache
library of the browser. The event reads had no data revision in their key. The features
kept idempotency keys in five different ways.

## Decision

- The browser fetches all data. The Server Component of a page renders only the frame
  around the client view, and the server holds no workspace identity.
- Each new read is a TanStack Query, and a schema validates its response.
- One key factory for each resource builds each cache key that holds a data revision.
  Thus only one function puts the data revision into a key (ADR-0001). A lint rule
  refuses a key written by hand in the run and report features.
- Each new write goes through one hook. The hook makes the idempotency key, keeps it
  while the outcome is unknown, and then invalidates the cache keys that its caller
  names. Feature hooks wrap it with their own message for a refused write.

Rule: `frontend/README.md`, "Reads and writes".

## Rejected options

- **Fetch on the server.** Two code paths would then send the workspace header. A page
  that the server rendered at data revision N could start in the browser at N+1.
  fermPlot is a tool for signed-in teams, and the time to the first picture is not its
  limit.
- **Fetch on the server, then give the cache to the browser.** Each page would have two
  data paths for the same keys. The slow pages are slow because of backend queries, and
  this does not hide them.

## What would show it wrong

- A measurement shows that a server render of the run page shows data much sooner than
  the browser does.
- The frontend mutation scores fall after logic moves from components into hooks
  (`docs/evidence/2026-10-24-mutation-scores-run-slice.md`). Then the tests did not move
  with the logic.
- A feature needs a key that depends on the state of a component and not on a resource.
  Then the key factory rule is too strict for that feature.

## Cost to reverse

Low. The key factories and the hook add code and replace nothing on the server. The lint
rule is one block of configuration.
