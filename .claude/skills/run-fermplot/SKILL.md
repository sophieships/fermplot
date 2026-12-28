---
name: run-fermplot
description: Start fermPlot's local stack on ports 8100 and 3100, open it as a development persona, walk the user paths that matter (landing, demo, upload, run detail, compare) and save screenshots. Use when asked to run, start, drive or screenshot the app, or to confirm a change works in the real product and not only in tests.
---

# Run fermPlot

## Start the stack

Ensure Docker Desktop is running (`docker info`; otherwise `open -a Docker` and wait ~10–30 s).
Always use project name `-p fermplot`:

```bash
docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
```

Ports: `5532` Postgres, `8100` API (OpenAPI `/docs`), `3100` web. First start migrates
and seeds `DEV_DATA_PROFILE=demo` (8-run Development Sandbox + 12-run Fictional Company
History, up to several minutes). Verify readiness:

```bash
curl -sf http://localhost:8100/health && curl -sf -o /dev/null http://localhost:3100/
```

Logs: `docker compose -p fermplot -f docker-compose.base.yml -f docker-compose.dev.yml logs -f backend worker frontend`.
`down` preserves data; `down -v` drops volumes and reseeds on next `up`. For a second
checkout, run natively against `localhost:5532` with `AUTH_MODE=disabled`: backend via
`UV_NO_SYNC=1 uv run python -m uvicorn app.main:app --log-config app/core/logging.json --port 8100`
and frontend via `bun run dev -- --port 3100 --strictPort` (with `BACKEND_URL` if needed).

## Personas and API checks

`AUTH_MODE=disabled` selects a persona via header `X-Dev-Persona` or cookie
`fermplot_dev_persona`: `developer` (default scientist in Development Sandbox,
`WS=00000000-0000-0000-0000-000000000100`), `workspace-administrator` (admin pages), or
`company-scientist`. Workspace routes require `X-Workspace-ID`:

```bash
curl -s -H 'X-Dev-Persona: developer' http://localhost:8100/api/auth/me
curl -s -H 'X-Dev-Persona: developer' -H "X-Workspace-ID: $WS" http://localhost:8100/api/runs
# Upload without browser (rate-limited to 5/min; synthetic_data_01 is pre-seeded):
curl -s -H 'X-Dev-Persona: developer' -H "X-Workspace-ID: $WS" \
  -H "Idempotency-Key: $(uuidgen)" \
  -F file=@backend/sample-data/synthetic_data_02.csv http://localhost:8100/api/upload
```

Public demo: https://alpha.fermplot.com/demo (4-hour read-only viewer; locally `/demo`
redirects to `/runs`).

## Key user paths

| Path | URL | Expected state |
| --- | --- | --- |
| Landing | `http://localhost:3100/` | Dashboard: Experiments, Needs attention, Recent activity |
| Demo | `https://alpha.fermplot.com/demo` | `/runs` with simulated-data banner and no edit controls |
| Upload | `http://localhost:3100/upload` | Pick `backend/sample-data/synthetic_data_02.csv`; links to new run once ingested |
| Run detail | `http://localhost:3100/runs/<id>` | Tabs: Overview, Data, Analysis, Assays, Quality, Mappings, Events |
| Compare | `http://localhost:3100/analytics/compare` | Pick 2–12 runs, metric picker, overlaid series |

A fresh seed shows a yellow "Observations withheld: metric catalogue changed" banner from
the seeded catalog (not from local changes).

## Screenshots

Save 1440 px PNGs under `<report-dir>/shots/<n>-<what>.png`:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
  --hide-scrollbars --window-size=1440,900 --virtual-time-budget=15000 \
  --screenshot="<report-dir>/shots/1-runs.png" http://localhost:3100/runs
```

For interactive flows, use a local browser tab (never reuse an existing user tab; set
`fermplot_dev_persona=workspace-administrator` on `localhost` for admin pages) or
Puppeteer from `frontend/node_modules` with the Chrome binary above.
