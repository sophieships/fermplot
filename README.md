# fermPlot

A web application for analysing bioprocess data from fermentation runs. Scientists upload
CSV exports, the backend ingests them into runs, and the frontend shows run lists, run
detail with time-series charts, run comparison, a metric library, curation, and offline
sample/assay data.

- Frontend: React 19 single-page app built with Vite, TanStack Router, TypeScript strict,
  Tailwind CSS v4, shadcn/ui, Apache ECharts, TanStack Query and Table, Zod, Vitest.
- Backend: FastAPI (Python 3.13), SQLAlchemy 2, Alembic, PostgreSQL 16, pandas/numpy/scipy.
- Deployment: Docker Compose with nginx in front; `alpha.fermplot.com` runs the same images.

## Setup

Prerequisites: Docker with Compose, Git. No secrets and no `.env` file are needed.

1. Clone the repository and start the stack from its root:

   ```bash
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
   ```

   The first start builds the images, migrates the database and loads the demo data. It
   takes several minutes, and the command returns when the stack is up.
2. Open http://localhost:3100. Sign-in is off in development. In the user menu, the
   development profile Company Scientist shows the 12 demo runs of Fictional Company
   History. API http://localhost:8100, OpenAPI http://localhost:8100/docs.

`.env.example` lists the settings you can override in a `.env` file. `DEV_DATA_PROFILE`
is `demo` when it is empty.

To run one service natively instead, see `backend/README.md` or `frontend/README.md`.

## Commands

- `make help` lists every target. `make ci` is the full local gate (needs the compose
  database, `docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db`); `make ci-fast` needs no
  services; `make test-changed BASE_REF=origin/main` is the inner loop.

## Where things are

| Path | Contents |
| --- | --- |
| `frontend/` | React single-page app; `frontend/README.md` |
| `backend/` | FastAPI service; `backend/README.md`, `backend/docs/API.md`, `backend/docs/DATABASE.md` |
| `docker/` | Dockerfiles, nginx; `docker/README.md` for local Compose operation |
| `docs/` | Index in `docs/README.md`: contracts, ops runbooks, performance evidence, design |
| `AGENTS.md` | Rules for coding agents; `CLAUDE.md` is a one-line import of it |

## License

Apache-2.0, see `LICENSE` and `NOTICE`. Issues and questions go to the GitHub issue tracker.
