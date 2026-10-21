---
name: run-fermplot
description: Start fermPlot's local stack on ports 8100 and 3100, open it as a development persona, walk the user paths that matter (landing, demo, upload, run detail, compare) and save screenshots. Use when asked to run, start, drive or screenshot the app, or to confirm a change works in the real product and not only in tests.
---

# Run fermPlot

## Start the stack

Docker Desktop must be running. `docker info` fails when it is not; then `open -a Docker`
and poll `docker info` until it succeeds, about 30 s.

From the checkout root:

    docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

The project name is always `fermplot`; another name creates a second set of volumes and
clashes on the ports. Published ports: 5532 Postgres, 8100 API, 3100 web. On first start
the backend container migrates, seeds identities and the metric catalog and loads
`DEV_DATA_PROFILE=minimal`, the eight-run Development Sandbox workspace; allow several
minutes. The stack is ready when both of these succeed:

    curl -sf http://localhost:8100/health
    curl -sf -o /dev/null http://localhost:3100/

Logs: `docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml logs -f backend worker frontend`.
`backend/` and `frontend/src/` are bind-mounted, so edits reload; a dependency change
needs `up -d --build`. The first request to each page compiles it: expect 10 to 30 s on a
cold frontend, then fast. `down` stops it and keeps the data; `down -v` drops the data and
the next `up` reseeds.

One host runs one stack on these ports. A second checkout runs natively instead:
backend `UV_NO_SYNC=1 uv run python -m uvicorn app.main:app --port 8100` with
`AUTH_MODE=disabled` and the database URLs from `docker-compose.dev.yml` rewritten to
`localhost:5532`; frontend `node node_modules/next/dist/bin/next dev --turbopack -p 3100`,
with `BACKEND_URL` pointing the `/api` rewrite at a different backend port if needed.

## Who you are

The dev stack runs with `AUTH_MODE=disabled`: every request runs as a development persona
chosen by the `X-Dev-Persona` header (curl) or the `fermplot_dev_persona` cookie (browser).
The default is `developer`, a scientist in the Development Sandbox. `workspace-administrator`
opens the admin pages (`/admin/access-requests`, `/settings/agent-credentials`);
`company-scientist` is the third. Every API call that reads workspace data needs
`X-Workspace-ID`; the web client sends it from the workspace switcher in the header.

    curl -s -H 'X-Dev-Persona: developer' http://localhost:8100/api/auth/me

returns the persona and the workspace ids it can use. OpenAPI is at http://localhost:8100/docs.

## The demo entry

The public demo is https://alpha.fermplot.com/demo: a read-only viewer session in
"Alpha Studies (simulated)" with no sign-in, four hours long. Locally, with auth disabled,
`/demo` sees a signed-in persona and redirects to `/runs`; the local entry is `/`.

## User paths

| Path | URL | What a working stack shows |
|---|---|---|
| Landing | http://localhost:3100/ | Dashboard: experiments overview and the needs-attention panel, workspace switcher in the header |
| Demo | https://alpha.fermplot.com/demo | Lands on `/runs` with the simulated-data banner and no edit controls |
| Upload | http://localhost:3100/upload | Pick `backend/sample-data/synthetic_data_01.csv`; the outcome links to the new run once the worker ingests it, within a minute |
| Run detail | http://localhost:3100/runs/<id> | Tabs Overview, Data (chart of mapped columns), Analysis, Assays, Quality; ids from `/runs` |
| Compare | http://localhost:3100/analytics/compare | Add runs (cap 12), choose a metric, overlaid series |

Other pages: `/experiments`, `/data-library` and `/data-library/metrics`, `/artifacts`,
`/boards`, `/reports`, `/templates`.

## Screenshots

Save under `<agent notes>`, 1440 px
wide, and cite each by absolute path from the report in the same folder. Headless Chrome
needs nothing installed and renders a page as the default persona:

    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
      --hide-scrollbars --window-size=1440,900 --virtual-time-budget=15000 \
      --screenshot=<agent notes> \
      http://localhost:3100/runs

For clicks, forms and uploads use the Claude in Chrome tools in a new tab, never one of
Sophie's open tabs; set the cookie `fermplot_dev_persona=workspace-administrator` on
localhost to switch persona. Chrome's network panel reports a client-aborted fetch as 503.
