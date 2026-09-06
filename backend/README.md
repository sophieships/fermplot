# Backend

FastAPI 0.135 on Python 3.13, SQLAlchemy 2 with PostgreSQL 16, Alembic migrations,
pandas/numpy/scipy for ingestion and analysis, uvicorn. Dependencies are managed with
[uv](https://docs.astral.sh/uv/) in `pyproject.toml` (PEP 735 groups: `test`, `docs`,
`dev` = both plus openpyxl; `dev` is synced by default).

## Setup

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh    # or: brew install uv
cd backend
uv sync                                             # creates .venv and installs everything
uv run alembic upgrade head                         # needs DATABASE_URL, see ../.env.example
uv run uvicorn app.main:app --reload --port 8000
curl http://localhost:8000/health
```

Native uvicorn serves on 8000; the compose stack maps the same service to 8100
(`../docker/README.md`). The compose database is on `localhost:5532`, user, password and
database all `fermplot`. OpenAPI UI is at `/docs`, ReDoc at `/redoc`.

Configuration is environment variables; `../.env.example` lists them all. The ones you
change most often:

- `DATABASE_URL`, `MIGRATION_DATABASE_URL` — application and owner DSNs.
- `AUTH_MODE` (`disabled` | `api_key` | `jwt`), `JWT_*` TTLs, `EMAIL_BACKEND`
  (`console` | `ses` | `disabled`), `ALLOWED_ORIGINS` (CORS list and the trusted-origin
  set for cookie auth routes), `UPLOAD_STORAGE_DIR` (default `backend/storage/uploads`).
- `RATE_LIMIT_*` — SlowAPI rate strings, defaults in `app/core/rate_limit.py`, per-route
  mapping in `docs/API.md`.

## Commands

```bash
uv run pytest -m "not integration"      # unit tests; integration tests need the test DSNs
uv run pytest tests/test_csv_processor.py -v
uv run ruff check .
uv run alembic revision --autogenerate -m "<what changed>"   # then read and trim it
uv run alembic upgrade head
cd docs/sphinx && make html             # model docs + ER diagram, output in _build/html
```

From the repo root, the Makefile wraps these with the right environment: `make ci-backend`
(unit + ruff + model-docstring validation), `make ci-integration` (Postgres lane; defaults
`TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` to the compose `fermplot_test`),
`make test-db-reset`, `make dev-db-rebuild` (guarded rebuild of a disposable local
development database), `make db-inventory`, `make db-backup`. `../docs/verification-commands.md`
has the full list.

Schema changes are new Alembic revisions on top of the frozen baseline
`pre_user_20260827_01`; never edit the baseline files or a merged revision. Rules:
`../docs/pre-v0-1-migration-policy.md`; schema overview: `docs/DATABASE.md`.

## Layout

```
backend/
├── app/              # FastAPI application: api/endpoints, core, db, models, schemas, services
├── alembic/          # baseline/ (frozen SQL) and versions/
├── scripts/          # dev-only tooling: synth_data, validate_model_docstrings (not in the image)
├── tests/
├── sample-data/      # CSV fixtures; v2 and v3 corpora
└── docs/             # API.md, DATABASE.md, sphinx/
```

Inside the container, uploads are under `/app/storage/uploads`, application data under
`/app/data`.

## API examples

Against the compose stack (8100) with API-key auth:

```bash
curl -X POST http://localhost:8100/api/upload -H "X-API-Key: ${DEV_API_KEY}" \
  -F "file=@sample-data/synthetic_data_01.csv"
curl -H "X-API-Key: ${DEV_API_KEY}" "http://localhost:8100/api/data/{file_id}"
curl -X POST -H "X-API-Key: ${DEV_API_KEY}" "http://localhost:8100/api/analyze/{file_id}"
```

Full reference, including auth modes, session cookies, invites and password reset:
`docs/API.md`.


## Temporal-boundary backfill recovery

`python scripts/backfill_temporal_boundaries.py --workspace <uuid-or-slug>` commits
one run at a time. Its boundaries, data revision and `updated` or `unchanged` audit
outcome commit together. A failed run rolls back and records a separate `failed`
outcome; later runs continue. Rerunning selects runs still missing boundaries, so
completed runs are not bumped again. Each outcome is an `audit_logs` run event whose
`after_json.operation` is `backfill_temporal_boundaries`; failures include the error
class, while the detailed exception stays in server logs. `--dry-run` performs no
data or ledger writes.
