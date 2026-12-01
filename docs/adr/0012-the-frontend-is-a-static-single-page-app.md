# ADR-0012: The frontend is a static single-page app

## Problem

Until #2684, a Next.js server ran in the frontend container. It did three things:

- It sent a page frame without data (ADR-0008).
- It forwarded `/api` requests to the backend.
- It sent a browser with no access cookie to the login page.

Each page then fetched its data in the browser. The server did no other work, but it had
costs:

- From October to November 2026, four Next.js security advisories were in server
  features that fermPlot does not use. Each advisory needed an upgrade and a deploy.
- Next.js puts scripts inline in the page. A content security policy that allows only
  scripts from fermPlot's own origin then needs a new nonce for each response.
- The build wrote the auth mode into the bundle, so one image served only one auth mode.
- Links and search parameters were plain strings without types, and 57 test files
  replaced the Next.js router with a mock.

## Decision

- The frontend is a set of static files. The nginx server in the frontend container
  serves them, and sends each path that is not a file to `index.html`. The router runs
  in the browser.
- The front nginx sends `/api` to the backend, as before.
- The browser asks the backend for the auth mode when the app starts. One image serves
  each auth mode.
- Before it shows a private page, the browser asks the backend who is signed in. The
  access cookie is HttpOnly, so the browser cannot read it.
- The content security policy allows scripts only from the same origin.

Rule: `frontend/README.md`, "Routes and serving".

## Rejected options

- **Keep Next.js and use only its client features.** The server stays in the image, its
  advisories still need deploys, and the policy still needs nonces.
- **Next.js static export.** It removes the server. But a page such as a run's page
  needs each id at build time, and the tests still mock the Next.js router.
- **React Router.** Its types for links and search parameters are weaker in a
  single-page app, and fermPlot already uses TanStack Query and TanStack Table.

## What would show it wrong

- The product needs pages that search engines index, or pages that a server fills with
  data. On 2026-11-30 no app page needed either; the landing site at fermplot.com is a
  separate site.
- A measurement shows that a cold load reaches its first screen much later than it did
  with the Next.js server.

## Cost to reverse

Medium. The route tree, the router module and the frontend image change. The features,
the API client and the backend do not.
