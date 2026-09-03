# FermPlot

A web application for analysing bioprocess data from fermentation runs. Scientists upload
CSV exports, the backend ingests them into runs, and the frontend shows run lists, run
detail with time-series charts, run comparison, a metric library, curation, and offline
sample/assay data.

- Frontend: Next.js 15 (App Router), TypeScript strict, Tailwind CSS v4, shadcn/ui,
  Apache ECharts, TanStack Table, Zod, Vitest.
- Backend: FastAPI (Python 3.13), SQLAlchemy 2, Alembic, PostgreSQL 16, pandas/numpy/scipy.
- Deployment: Docker Compose with nginx in front; `beta.fermplot.com` runs the same images.

## Setup

Prerequisites: Docker with Compose, Git.

1. Secrets. `.env` files come from the private `sophieships/dev-secrets` repo (SOPS + age);
   run its `bootstrap.sh` after cloning. `.env.example` lists the expected variables.
2. Hooks. `git config core.hooksPath .githooks`. The pre-commit hook runs `gitleaks` on
   staged changes; install it from https://github.com/gitleaks/gitleaks#installing.
3. Start the stack:

   ```bash
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
   ```

   Frontend http://localhost:3100, API http://localhost:8100, OpenAPI http://localhost:8100/docs.

To run one service natively instead, see `backend/README.md` or `frontend/README.md`.

## Commands

- `make help` lists every target. `make ci` is the full local gate (needs the compose
  database, `docker compose -f docker-compose.dev.yml up -d db`); `make ci-fast` needs no
  services; `make test-changed BASE_REF=origin/main` is the inner loop.
- `bash scripts/discover.sh [overview|structure|tech|api|dev|data|docs|health]` prints the
  current project state.

## Where things are

| Path | Contents |
| --- | --- |
| `frontend/` | Next.js app; `frontend/README.md` |
| `backend/` | FastAPI service; `backend/README.md`, `backend/docs/API.md`, `backend/docs/DATABASE.md` |
| `docker/` | Dockerfiles, nginx; `docker/README.md` for local Compose operation |
| `docs/` | Index in `docs/README.md`: contracts, ops runbooks, performance evidence, design |
| `AGENTS.md` | Rules for coding agents; `CLAUDE.md` is a one-line import of it |

## License

MIT, see `LICENSE`. Issues and questions go to the GitHub issue tracker.
