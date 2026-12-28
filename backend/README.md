# Backend

FastAPI on Python 3.13, SQLAlchemy 2, PostgreSQL 16, Alembic, pandas/NumPy/SciPy,
uvicorn. [uv](https://docs.astral.sh/uv/) manages dependencies in `pyproject.toml` (PEP
735 groups: `test`, `lint`, `mcp`, `reference`, `test-audit`, and `dev`, which includes
`test`; `uv sync` installs `dev` by default).

## Setup

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh    # or: brew install uv
cd backend
uv sync
uv run alembic upgrade head                        # needs DATABASE_URL (see ../.env.example)
uv run uvicorn app.main:app --log-config app/core/logging.json --reload --port 8000
curl http://localhost:8000/health
```

Native uvicorn listens on `8000` (Compose maps `8100`; see [`../docker/README.md`](../docker/README.md)).
Compose PostgreSQL listens on `localhost:5532` (user/password/db `fermplot`). OpenAPI UI is
at `/docs`, ReDoc at `/redoc`, live schema introspection at `/api/docs/schema`, and the
golden OpenAPI snapshot at `../docs/contracts/fixtures/golden/openapi.json`.

Key environment variables (all listed in `../.env.example`): `DATABASE_URL`,
`MIGRATION_DATABASE_URL`, `AUTH_MODE` (`jwt` default, `disabled` in dev), `JWT_*`,
`EMAIL_BACKEND` (`console` | `ses` | `disabled`), `ALLOWED_ORIGINS` (CORS + trusted cookie
origins), `UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`), `RATE_LIMIT_*`
(defaults in `app/core/rate_limit.py`).

## Commands and layout

```bash
uv run pytest -m "not integration"
uv run ruff check .
uv run alembic revision --autogenerate -m "<what changed>"   # review and trim
uv run alembic upgrade head
```

From the repo root, `make help` lists common targets (`make ci-backend`,
`make ci-integration`, `make test-db-reset`, `make dev-db-rebuild`, `make db-inventory`,
`make db-backup`). Schema changes are new Alembic revisions on top of frozen baseline
`pre_user_20260827_01`; never edit `alembic/baseline/` or merged revisions.

```
backend/
├── app/          # FastAPI app: api/endpoints, core, db, models, schemas, services
├── alembic/      # baseline/ (frozen SQL) and versions/
├── scripts/      # dev tooling: synth_data, analysis_scoring, effects_reference (not in image)
├── tests/
├── sample-data/  # CSV fixtures; v2 and v3 corpora
└── docs/         # UPLOAD.md
```

In containers, uploads live under `/app/storage/uploads` and app data under `/app/data`.
