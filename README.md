# fermPlot

[![Checks on main](https://img.shields.io/github/checks-status/sophieships/fermplot/main?label=checks%20on%20main)](https://github.com/sophieships/fermplot/commits/main)
[![Release](https://img.shields.io/github/v/release/sophieships/fermplot)](https://github.com/sophieships/fermplot/releases/latest)
[![Coverage](https://codecov.io/gh/sophieships/fermplot/graph/badge.svg?branch=main)](https://app.codecov.io/gh/sophieships/fermplot)
[![License](https://img.shields.io/github/license/sophieships/fermplot)](LICENSE)
[![Python](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fsophieships%2Ffermplot%2Fmain%2Fbackend%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=python)](backend/pyproject.toml)

fermPlot keeps a shared record of bioprocess runs. A run is one fermentation in one vessel.
You upload the online data from the bioreactor and the offline assay results from the lab.
fermPlot reads each file in full or refuses it with the row, column and cell that failed.
It stores the raw value, the normalized value and your curations separately. You can then
plot a run, compare runs and export a run with its provenance.

fermPlot is self-hosted. One deployment serves one organization. Each team works in its own
workspace. A read-only demo with simulated data runs at https://alpha.fermplot.com/demo.

![The demo's Compare page: product concentration and methanol concentration for 12 simulated runs at four methanol setpoints, aligned to inoculation](docs/images/compare-runs.png)

## Try it

The demo needs no sign-in, and a demo session lasts four hours. It opens on the Compare
page above. Besides runs, it shows experiments, saved results, boards and a published report.

To run fermPlot on your own machine, you need Docker with Compose and Git.
You need no secrets and no `.env` file.

1. Clone the repository.
2. Start the stack from the repository root.

   ```bash
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
   ```

3. Open http://localhost:3100 after the stack starts.

On first start, Docker Compose builds the images and the backend migrates the database
and loads the demo data. This takes several minutes. The command returns when the stack
is up.

Sign-in is off in development. In the user menu, the development profile Company Scientist
shows the 12 demo runs of Fictional Company
   History. The API is at http://localhost:8100. OpenAPI is at http://localhost:8100/docs.

Stop it with `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml down`.
Add `-v` to delete the data. `.env.example` lists the settings you can override in a `.env`
file; `DEV_DATA_PROFILE` is `demo` when it is empty. [`docker/README.md`](docker/README.md)
has the other modes. `backend/README.md` and `frontend/README.md` explain how to run one
service natively.

A mechanistic reactor simulator generates the local demo data. It writes the true
values for every run so you can score the analysis against them
([`docs/synthetic-corpus-simulators.md`](docs/synthetic-corpus-simulators.md)).

The Public example workspace uses Tamminen, A., Turunen, R., Barth, D., Vidgren, V., and
Wiebe, M. G. (2022). *Data for growth of marine Trichoderma sp. T2 in ambr250 to produce
mucic acid*.

Zenodo. [10.5281/zenodo.5846028](https://doi.org/10.5281/zenodo.5846028).
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

A local start includes experiments and responses. Calculating and retaining response
results requires a retained-storage plan and an active catalog plan. Artifacts, reports
and agent access default to off. See the [workbench capability guide](docs/ops/workbench-capabilities.md).

## Files it reads

| File | How |
| --- | --- |
| Time-series CSV | Plain parser. A `Time (h)` column (elapsed hours) or a `Timestamp` column, then one column per channel. |
| Assay CSV | Plain parser. Columns `sample_code`, `analyte`, `value`, `unit`, and `sample_time_hours` or `sample_timestamp`. |
| Other tables (`.csv`, `.tsv`, `.txt`, `.xlsx`) | Layout review. fermPlot proposes a layout profile from the file. You check a preview and approve it. The next file in the same layout uses the approved profile. |
| ambr 250 station export | A ZIP built with `scripts/pack_ambr_station.py`. You select channels and an optional time interval. |
| Roche Cedex Bio HT export, Beckman Vi-CELL XR report, ChemoMetec NucleoView NC-200 report | Analyzer readers. You map each test or result line to a metric. |

fermPlot reads a naive timestamp in the time zone you give at upload. fermPlot refuses
a nonexistent or ambiguous local time in that zone without shifting it.

The upload rules and refusal codes are in [`backend/docs/UPLOAD.md`](backend/docs/UPLOAD.md).

## What you can do with runs

- **Overlay offline assays on online data.** The run's Data tab plots assay results on the
  same time axis as the online channels.
- **Plot off-gas rates.** Declare the gas source from the run actions menu. The Data tab
  shows derived OUR, CER, RQ and cumulative exchange beside reported controller readings.
- **Compare runs.** Overlay a channel across runs, aligned to inoculation, to induction, to
  each run's start or on clock time. A summary table gives the last, maximum, minimum or
  mean value, or the value at a time. The Off-gas series picker overlays a derived series
  across the selected runs on an elapsed-hour axis.
- **Curate with history.** Mark a reading suspect or invalid, change a value, change a
  channel's metric or add a deviation note. Each curation is a recorded action that you can
  reverse. The raw and normalized values stay as ingested. When fermPlot reprocesses a source,
  it applies the eligible curations again and records why any could not apply.
- **Export a run bundle.** One ZIP holds the run's time series, assay results, events,
  phases, source files, curation actions and a manifest with the run's data revision.
- **Find a growth window.** fermPlot suggests an exponential window on a biomass channel.
- **Calculate material balances.** fermPlot accounts for changes in working volume and
  the feed additions and sample withdrawals you record. It calculates how much of each
  substance the culture produces or consumes. You can check closure for carbon, nitrogen,
  electrons and total broth mass
  ([material balances](docs/contracts/reactor-balance.md) and
  [closure calculations](docs/contracts/reactor-closure.md)).

## Experiments, results and reports

- **Plan an experiment.** Declare the factors, their levels and the replicates, attach runs, and
  calculate one result per run for each response
  ([`docs/contracts/analysis-plan.md`](docs/contracts/analysis-plan.md)).
- **Estimate effects.** The Effects view of an experiment's Results tab fits one model to one
  response. The model estimates the effect of each factor against its reference level.
  When the design cannot support an answer, the view gives a named refusal and no number.
  Examples include no residual degrees of freedom, a rank-deficient design and undeclared replicates
  ([`docs/contracts/study-effects.md`](docs/contracts/study-effects.md)).
- **Save a result.** A saved result is a fixed snapshot of its definition and evidence. A
  refresh saves new evidence beside the old one
  ([`docs/contracts/artifacts.md`](docs/contracts/artifacts.md)).
- **Arrange a board.** A board holds saved results and written notes. Each note pins the
  exact versions of the results its author used when writing it
  ([`docs/contracts/artifacts.md`](docs/contracts/artifacts.md)).
- **Publish a report.** Publishing a board makes a frozen report edition. Each
  figure in the edition has a pin to its exact data. Each written note cites the results
  it relies on. Only a person can publish ([`docs/contracts/artifacts.md`](docs/contracts/artifacts.md)).

## AI assistants through MCP

`make mcp-serve` starts a local MCP server that a scientist's AI assistant runs on the
scientist's own machine. Each tool call is one request to the fermPlot API under a
delegated key that the scientist creates in fermPlot and can revoke. The key has a set of
scopes and expires after at most 90 days. It never reaches beyond what the scientist can
see.

The assistant can find experiments and runs, query data, preview results, and draft experiments,
saved results and boards. It cannot publish, export, start an experiment, assign runs, change
data or manage keys, so what it drafts waits for a person.
[`docs/contracts/local-mcp.md`](docs/contracts/local-mcp.md) has the rules and the three
environment variables the server needs, and [`docs/contracts/mcp/`](docs/contracts/mcp/)
has the tool reference, which `make mcp-guide` regenerates.

## Engineering

### Stack

- Backend: Python 3.13, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, pandas, NumPy, SciPy.
- Frontend: React 19 single-page app built with Vite, TanStack Router, TypeScript strict,
  Tailwind CSS v4, shadcn/ui, Apache ECharts, TanStack Query and Table, Zod.
- A worker process runs ingestion and background jobs from the same database.
- Docker Compose for development and deployment, with nginx in front in production.
  alpha.fermplot.com runs the same images.

### Architecture

[`docs/architecture.md`](docs/architecture.md) explains how the parts connect in plain
words. The main rules:

- A workspace owns its private data. Metrics, units and organisms are global. A workspace
  or object you cannot see answers a generic `404`.
- Workspace writes execute through one command runner. It takes an advisory lock, checks
  visibility and any applicable capability gate, and stores a receipt so a matching retry
  returns the stored result. Platform and credential writes use a separate bounded global
  runner without workspace receipts.
- A reading has three layers: raw, normalized and curated.
- Run, job and file status changes follow declared state machines. Database triggers refuse
  any other move.
- The database enforces same-workspace links. The application code also checks them.

[`docs/contracts/`](docs/contracts/) holds the detailed rules, and
[`GLOSSARY.md`](GLOSSARY.md) defines the domain terms.

### Testing

- Backend: pytest unit tests, and integration tests against a disposable PostgreSQL
  database per checkout.
- Frontend: Vitest component and unit tests, and a Playwright browser journey on the
  production build.
- Scientific regression: `make ci-scientific` runs a fixed synthetic profile through
  ingestion and evaluation and checks it against independent arithmetic and unit goldens.
  A changed result needs a new evaluator or resolver version, which marks stored results
  stale.
- Contract conformance: golden tests per route against the OpenAPI document, and a
  set of generative tests that runs nightly.
- Analysis scoring: `make analysis-scoring` scores the analysis against the known truth
  of the synthetic data generator.
- Clean clone: a pull request that changes the setup starts a fresh clone with the command
  above and draws a demo run in a browser.
- Coverage: `make coverage` runs the backend unit and integration tests with coverage.py
  and writes HTML and XML reports. `make coverage-frontend` runs the frontend unit tests
  with V8 coverage. A nightly workflow runs both and uploads the reports to
  [Codecov](https://app.codecov.io/gh/sophieships/fermplot) under the `backend` and
  `frontend` flags.

### Measured results

Each file in [`docs/evidence/`](docs/evidence/) records one measurement with its commit,
host and command.

- [Holdout analysis scoring](docs/evidence/2026-11-15-analysis-scoring-holdout.md) compares
  growth rates and ethanol yield with the generator's true values for 180 simulated runs.
  The developers used none of these runs to develop analysis changes. The
  [biomass yield on the same runs](docs/evidence/2026-11-15-biomass-yield-holdout.md) also
  uses the generator's true values.
- [Experiment effects calibration](docs/evidence/2026-11-16-study-effects-calibration.md)
  uses 400 separately generated simulations of the experiment. It measures how often the effects model's 95% interval
  covers the known true value. It also measures how often the model reports an effect
  when there is none.
- [Public intake set](docs/evidence/2026-11-30-intake-public-set.md): which of 21 public
  instrument files fermPlot reads, which it refuses and with which code, and which have no
  layout yet.
- [Backend test coverage](docs/evidence/2026-12-01-backend-coverage.md): statement and
  branch coverage of the backend package by its unit and integration tests, in one run.
- [Mutation scores for run code](docs/evidence/2026-10-24-mutation-scores-run-slice.md)
  give the share of small, deliberate changes to run endpoints and frontend run code
  that tests catch.
- [`docs/performance/`](docs/performance/): earlier database and query measurements.

### Gates

`make help` lists every target.

- `make ci-fast`: static checks and tests that need no services.
- `make test-changed BASE_REF=origin/main`: the inner loop, the tests your diff selects.
- `make ci`: the full gate. It needs the compose database
  (`docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`).
- `make ci-pr BASE_REF=origin/main`: the pull-request gate. It runs static checks, a set
  of `core` tests every change must keep, and the tests the diff selects.
- A merge train runs every lane on the combined tree of queued pull requests before it
  merges them. Each commit the train merges to `main` carries its `merge train` status.
  The status links to the CI run that passed on that tree. The "checks on main" badge
  reads the status.
- Ratchets only tighten: code metrics, import contracts, a type-error baseline and the list
  of database commits outside the command runners.

### Where things are

| Path | Contents |
| --- | --- |
| `frontend/` | React single-page app; `frontend/README.md` |
| `backend/` | FastAPI service; `backend/README.md`, `backend/docs/API.md`, `backend/docs/DATABASE.md` |
| `docker/` | Dockerfiles, nginx; `docker/README.md` for local Compose operation |
| `docs/` | Index in `docs/README.md`: contracts, ops runbooks, performance evidence, design |
| `docs/design/` | The interface's visual language; `docs/design/README.md` |
| `AGENTS.md` | Rules for coding agents; `CLAUDE.md` is a one-line import of it |

## Contributing

Issues and questions go to the GitHub issue tracker. [`CONTRIBUTING.md`](CONTRIBUTING.md)
says how to run the tests and what a pull request needs. Report a vulnerability as
[`SECURITY.md`](SECURITY.md) says, not in an issue.
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) applies in every project space.

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

The test data in `backend/tests/fixtures/ambr/` is not under Apache-2.0. It is ABPDU
data for noncommercial use only. See the [`NOTICE`](backend/tests/fixtures/ambr/NOTICE)
in that folder.
