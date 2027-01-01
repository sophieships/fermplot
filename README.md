# fermPlot

[Install fermPlot for your lab](docs/self-host.md) · Docker on Linux or Mac, no build required.

[![Checks on main](https://img.shields.io/github/checks-status/sophieships/fermplot/main?label=checks%20on%20main)](https://github.com/sophieships/fermplot/commits/main)
[![Release](https://img.shields.io/github/v/release/sophieships/fermplot)](https://github.com/sophieships/fermplot/releases/latest)
[![Coverage](https://codecov.io/gh/sophieships/fermplot/graph/badge.svg?branch=main)](https://app.codecov.io/gh/sophieships/fermplot)
[![License](https://img.shields.io/github/license/sophieships/fermplot)](LICENSE)
[![Python](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fsophieships%2Ffermplot%2Fmain%2Fbackend%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=python)](backend/pyproject.toml)

fermPlot keeps a shared record of bioprocess runs (one fermentation per vessel). Upload
online bioreactor exports, offline lab assays and event logs, or
[watch an instrument folder](docs/folder-watch.md). Reviewed layouts keep clear readings
and list what was left out in the preview, run sources and export. A missing value at a known
time stays on the run clock. Results show how many readings were skipped. Files with no readable majority
or an unsafe layout are refused. Retained source files, ingested channels, and
scientist point overrides stay separate so plots, comparisons, material balances,
experiments, and exported run bundles remain traceable.

fermPlot is self-hosted (one deployment per organization, team workspaces inside). Try the
read-only simulated demo at https://alpha.fermplot.com/demo (no sign-in, 4-hour session).

![The demo's Compare page: product concentration and methanol concentration for 12 simulated runs at four methanol setpoints, aligned to inoculation](docs/images/compare-runs.png)

## Try it

Requires Docker Compose and Git (no secrets or `.env` file needed):

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
```

Open http://localhost:3100 (API at http://localhost:8100, OpenAPI at
http://localhost:8100/docs). First startup builds images, runs migrations, and loads
`DEV_DATA_PROFILE=demo` (sandbox + 12-run simulated company history) with sign-in disabled
(switch personas in the user menu). Stop with `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down`
(add `-v` to wipe volumes). See [`.env.example`](.env.example) for feature flags and
settings, [`docker/README.md`](docker/README.md) for other Compose modes, and
[`backend/README.md`](backend/README.md) / [`frontend/README.md`](frontend/README.md)
for native development.

The Public example workspace uses Tamminen, A., Turunen, R., Barth, D., Vidgren, V., and
Wiebe, M. G. (2022). *Data for growth of marine Trichoderma sp. T2 in ambr250 to produce
mucic acid*. Zenodo. [10.5281/zenodo.5846028](https://doi.org/10.5281/zenodo.5846028).
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Files it reads

Drop a folder, several files or a ZIP on Upload. Check the proposed readers and runs,
then confirm the ready files together. Review a new layout once to save it for matching
files.

| File | How |
| --- | --- |
| Run events (CSV, TSV, TXT, XLSX) | Events → Import events. Select time and label columns, plus a run name for multiple runs |
| Time-series CSV | Plain parser (`Time (h)` or `Timestamp`, plus channel columns) |
| Assay CSV | Plain parser (`sample_code`, `analyte`, `value`, `unit`, `sample_time_hours` or `sample_timestamp`) |
| Endpoint CSV | Sample or well names and numeric columns, or assay rows without a collection time. Shown as a table. |

| Scripted exports / other tables (`.csv`, `.tsv`, `.txt`, `.lvm`, `.xlsx`) | Specified schema or reviewed layout profiles reused across matching files |
| ambr 250 station export | ZIP built with `scripts/pack_ambr_station.py` with channel and interval selection |
| Roche Cedex Bio HT, Beckman Vi-CELL XR, ChemoMetec NucleoView NC-200 | Dedicated analyzer readers with per-analyte metric mapping |

A new installation includes reviewed units for common metrics. A run shows readings
that still need a unit or metric review as reported in the file. The export marks them
with the reason they are excluded from calculations and comparisons.


Reviewed layouts read decimal commas, grouped digits, percentages, elapsed days and clocks
longer than 24 hours. They can combine date and time columns and ask which date comes
first when the file supports both day-first and month-first dates. If a controller clock
appears to have reset, confirm its dates, supply the actual start in the upload time zone, or leave the file
out. A reset partway through a file moves only the affected segment.
Naive timestamps use the upload timezone and refuse nonexistent or ambiguous local times
without shifting. See [`backend/docs/UPLOAD.md`](backend/docs/UPLOAD.md) for upload modes.

## Capabilities

- **Runs, assays, and off-gas:** overlay offline assays and derived OUR/CER/RQ series on
  online channels, compare runs aligned to inoculation/induction/start/clock time, suggest
  exponential growth windows, curate readings reversibly via point overrides on top of
  immutable ingested channels and retained source files, and export provenance-rich ZIP
  bundles.
- **Material balances:** unsteady-state species balances and carbon, nitrogen, electron,
  and total-mass closures accounting for volume, feeds, samples, and gas exchange
  ([`docs/scientific-methods.md`](docs/scientific-methods.md)).
- **Experiments, effects, and reports:** design experiments, evaluate per-run responses,
  fit guarded Effects models that return named refusals when a design lacks support
  ([`docs/statistical-methods.md`](docs/statistical-methods.md)), snapshot saved results,
  arrange boards with version-pinned notes, and publish immutable human-authored reports.
- **Data export:** On **Runs**, choose **Add column** and a metric and aggregation.
  **Export CSV** and **Export Excel** read the current summaries for all matching runs.
  With rows selected, use **Export CSV** or **Export Excel summary** for just those runs.
  Each metric has a value, a unit and notes for withheld or skipped readings.
  Export individual runs as
  self-describing ZIP bundles (plain CSV, JSON, JSON Lines, retained source files, and
  SHA-256 manifests), export a workspace in one click within synchronous size and time
  limits (with embedded JSON Schemas and an offline `fp verify-bundle` verifier), or take
  full PostgreSQL `pg_dump` and `/app/storage` backups for larger deployments.
- **AI assistants via MCP:** `make mcp-serve` runs a local MCP server against the API using
  a user-issued, scoped, revocable delegated key (≤ 90 days) whose MCP tools read, preview,
  and draft without publishing, exporting, mutating data, or managing keys (scientific-only
  bundle export requires an explicit workspace-admin `export:read` grant). Configure
  `FERMPLOT_API_ORIGIN`, `FERMPLOT_API_TOKEN`, and `FERMPLOT_WORKSPACE_ID`
  (`backend/app/mcp/`; tool manifest at
  [`docs/contracts/mcp/tools.json`](docs/contracts/mcp/tools.json), regenerated by
  `make mcp-guide`).

## Engineering

- **Stack:** Python 3.13, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, pandas/NumPy/SciPy;
  React 19, Vite, TanStack Router/Query/Table, TypeScript strict, Tailwind v4, shadcn/ui,
  ECharts, Zod; unified worker process; Docker Compose + nginx.
- **Architecture and rules:** [`docs/architecture.md`](docs/architecture.md) covers
  workspace isolation (`X-Workspace-ID`, generic `404`), single-runner workspace commands
  with advisory locks and idempotency receipts (plus a bounded global runner for
  platform/credential writes), retained source files, ingested channels, and point
  overrides, trigger-enforced state machines, and database-level workspace lineage. Domain
  terms live in
  [`GLOSSARY.md`](GLOSSARY.md); machine-checked route, OpenAPI, MCP, and scientific
  fixtures live under [`docs/contracts/`](docs/contracts/).
- **Gates:** `make help` lists common targets. Use `make ci-fast` (no DB),
  `make test-changed BASE_REF=origin/main` (diff-selected inner loop),
  `make ci-pr BASE_REF=origin/main` (PR gate), `make ci` (full gate with Compose DB),
  `make ci-scientific` (synthetic regression baselines), and `make coverage` /
  `make coverage-frontend`.

| Path | Contents |
| --- | --- |
| `frontend/` | React SPA ([`frontend/README.md`](frontend/README.md)) |
| `backend/` | FastAPI service ([`backend/README.md`](backend/README.md), [`backend/docs/UPLOAD.md`](backend/docs/UPLOAD.md)) |
| `docker/` | Dockerfiles and nginx ([`docker/README.md`](docker/README.md)) |
| `docs/` | Architecture, scientific/statistical methods, contracts/fixtures, ops runbooks |
| `AGENTS.md` | Agent coding rules (`CLAUDE.md` imports it) |

## Contributing and license

See [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md), and
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

fermPlot is developed with heavy AI assistance alongside human review, automated
statistical and scientific regression suites, and machine-checked API, schema, and proof
gates (e.g., `make ci`, `make ci-scientific`, `make ci-support-proof`).

Licensed under Apache-2.0 ([`LICENSE`](LICENSE), [`NOTICE`](NOTICE)). Test data in
`backend/tests/fixtures/ambr/` is ABPDU data for noncommercial use only — see
[`backend/tests/fixtures/ambr/NOTICE`](backend/tests/fixtures/ambr/NOTICE).
