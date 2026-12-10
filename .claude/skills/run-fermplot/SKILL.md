---
name: run-fermplot
description: Start fermPlot's local stack on ports 8100 and 3100, open it as a development persona, walk the user paths that matter (landing, demo, upload, run detail, compare) and save screenshots. Use when asked to run, start, drive or screenshot the app, or to confirm a change works in the real product and not only in tests.
---

# Run fermPlot

## Start the stack

Docker Desktop must be running. `docker info` fails when it is not; then `open -a Docker`
and poll `docker info` until it succeeds, about 10 to 30 s.

From the checkout root:

    docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

The project name is always `fermplot`; another name creates a second set of volumes and
clashes on the ports. Published ports: 5532 Postgres, 8100 API, 3100 web. On first start,
the backend container migrates the database and seeds identities and the metric catalog.
It loads `DEV_DATA_PROFILE=demo`, which includes the eight-run Development Sandbox and
the 12-run Fictional
Company History. This takes several minutes.

The first `up` waits for that load, up to the backend's 20-minute start period. If it still ends with `dependency failed to start:
container fermplot-backend is unhealthy`, wait until the first readiness check below
passes, then rerun the same `up` command. The stack is ready when both of these succeed:

    curl -sf http://localhost:8100/health
    curl -sf -o /dev/null http://localhost:3100/

Logs: `docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml logs -f backend worker frontend`.
`backend/` and `frontend/src/` are bind-mounted, so edits reload; a dependency change
needs `up -d --build`. `down` stops it and keeps the data; `down -v` drops the data and
the next `up` reseeds.

One host runs one stack on these ports. Run a second checkout natively. Run the backend with
`UV_NO_SYNC=1 uv run python -m uvicorn app.main:app --log-config app/core/logging.json --port 8100`.
Set `AUTH_MODE=disabled` and change the database URLs from `docker-compose.dev.yml` to use
`localhost:5532`. Run the frontend with `bun run dev -- --port 3100 --strictPort`.
If needed, use `BACKEND_URL` to point the `/api` proxy at a different backend port.

## Who you are

The dev stack runs with `AUTH_MODE=disabled`: every request runs as a development persona
chosen by the `X-Dev-Persona` header (curl) or the `fermplot_dev_persona` cookie (browser).
The default is `developer`, a scientist in the Development Sandbox. `workspace-administrator`
opens the admin pages (`/admin/access-requests`, `/settings/agent-credentials`);
`company-scientist` is the third. Every API call that reads workspace data needs
`X-Workspace-ID`; the web client sends it for the workspace named in the sidebar footer
under the persona.

    curl -s -H 'X-Dev-Persona: developer' http://localhost:8100/api/auth/me
    curl -s -H 'X-Dev-Persona: developer' -H "X-Workspace-ID: $WS" http://localhost:8100/api/runs

The first returns the persona and its workspaces; the Development Sandbox is
`WS=00000000-0000-0000-0000-000000000100`. The second lists the eight seeded runs,
`run_1001_clean` to `run_1007_dropout` plus `synthetic_data_01`, with their ids. OpenAPI is
at http://localhost:8100/docs.

## The demo entry

The public demo is https://alpha.fermplot.com/demo: a read-only viewer session in
"Alpha Studies (simulated)" with no sign-in, four hours long. Locally, with auth disabled,
`/demo` sees a signed-in persona and redirects to `/runs`; the local entry is `/`.

## User paths

| Path | URL | What a working stack shows |
|---|---|---|
| Landing | http://localhost:3100/ | Dashboard: Experiments, Needs attention listing the flagged runs, Recent activity |
| Demo | https://alpha.fermplot.com/demo | Lands on `/runs` with the simulated-data banner and no edit controls |
| Upload | http://localhost:3100/upload | Pick `backend/sample-data/synthetic_data_02.csv` (01 is already seeded); the outcome links to the new run once the worker ingests it, within a minute |
| Run detail | http://localhost:3100/runs/<id> | Tabs Overview, Data (chart of mapped columns), Analysis, Assays, Quality, Mappings, Events |
| Compare | http://localhost:3100/analytics/compare | Empty state "Pick 2–12 runs to compare" with Add runs; then a metric picker and overlaid series |

After a fresh seed, every page shows a yellow "Observations withheld: metric catalogue changed"
banner with a Review and repair button; this comes from the seeded catalog, not from local
changes under test. Other pages include `/experiments`, `/data-library` and
`/data-library/metrics`, `/artifacts`, `/boards`, `/reports`, and `/templates`.

Upload without a browser:

    curl -s -H 'X-Dev-Persona: developer' -H "X-Workspace-ID: $WS" \
      -F file=@backend/sample-data/synthetic_data_02.csv http://localhost:8100/api/upload

returns the new `run_id` with status `pending`; `GET /api/runs/<run_id>` reads `draft` while
the worker ingests and `completed` within a minute, when `/runs/<run_id>` shows the data.
`POST /api/upload` is rate-limited to five a minute.

## Screenshots

Save under `<report-dir>/shots/<n>-<what>.png`, 1440 px
wide, and cite each by absolute path from the report in the same folder. Headless Chrome
needs nothing installed and renders a page as the default persona in 5 to 10 s:

    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
      --hide-scrollbars --window-size=1440,900 --virtual-time-budget=15000 \
      --screenshot="<report-dir>/shots/1-runs.png" \
      http://localhost:3100/runs

For clicks and forms, the Claude in Chrome tools work only when `list_connected_browsers`
reports a browser with `isLocal: true`. A remote browser cannot reach this stack's localhost.
Use a new tab, never one of Sophie's open tabs; the cookie
`fermplot_dev_persona=workspace-administrator` on localhost switches persona. Without a
local browser, drive clicks with puppeteer from `frontend/node_modules`, launched with
`executablePath` set to the Chrome binary above. Chrome's network panel reports a
client-aborted fetch as 503.
