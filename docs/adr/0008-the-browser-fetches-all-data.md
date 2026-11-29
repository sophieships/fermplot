# ADR-0008: The browser fetches all data, and one function for each type of data names the copies that the browser keeps

## Problem

A page can get its data in two ways. The frontend server can fetch the data and send a
complete page. Or the frontend server sends only the page layout, and the browser
fetches the data. Almost every fermPlot page already used the second way. All requests
went through one client, and a schema checked each response.

The browser keeps a copy of each response under a name (a cache key). The name lets the
browser find the copy again, and discard it after a change. The names were not uniform:

- The code built the names in many places. Only one type of data had one function that
  built its names (a key factory).
- The browser fetched the run record outside the cache library (TanStack Query).
- The names for the copies of events held no data revision. Such a copy could stay
  after the data changed.
- The features kept idempotency keys in five different ways.

## Decision

- The browser fetches all data. The frontend server sends only the page layout. It
  fetches no data, and it does not know which workspace the person selected.
- Each new read uses the cache library. Endpoints use generated OpenAPI response types
  or check the response with a runtime schema.
- One function for each type of data, such as runs or reports, names each copy. The
  function adds the data revision to the name (ADR-0001). Thus the browser does not show
  run data that is older than the newest data revision it received.
- A lint rule is an automatic check of the code. One lint rule refuses a name that a
  developer writes by hand in the run and report features.
- Each new change goes through one shared function, the write hook. The write hook
  makes the idempotency key and keeps it while the outcome is unknown, so a retry sends
  the same key. After the change, it discards the copies that its caller names. Each
  feature adds its own message for a refused change.

Rule: `frontend/README.md`, "Reads and writes".

## Rejected options

- **Fetch on the frontend server.** Two parts of the code would then each send the
  selected workspace. A page that the server made at data revision N could meet data
  revision N+1 in the browser. fermPlot is a tool for signed-in teams, so the speed of
  the first screen matters little.
- **Fetch on the frontend server, then give the copies to the browser.** Each page
  would get its data in two ways. The slow pages are slow because their database
  queries are slow, and this option does not make those queries faster.

## What would show it wrong

- A measurement shows that the run page shows data much sooner when the frontend server
  fetches it.
- The frontend tests catch a smaller share of planted faults after logic moves from
  components into shared functions. Then the tests did not move with the logic. The
  measured share rose from 59.7 % to 69.5 %
  (`docs/evidence/2026-10-24-mutation-scores-run-slice.md`).
- A feature needs a name that depends on what a component shows at that moment, and not
  on a type of data. Then the rule is too strict for that feature.

## Cost to reverse

Low. The naming functions and the write hook add code and replace nothing on the
server. The lint rule is one block of configuration.
