"""Each registered GET route charges its own budget before entering database work.

The probe hands every route a session with no bind, so a request that passes the limiter
stops at its first statement and answers 200.
"""

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from slowapi.errors import RateLimitExceeded
from sqlalchemy import Column, Integer, MetaData, Table, create_engine
from sqlalchemy.exc import UnboundExecutionError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.admission import get_scientific_db
from app.api.endpoints import docs
from app.auth import get_authorization_context, require_auth
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.main import app

RUN_ID = "00000000-0000-4000-8000-000000000001"
PATHS = [
    "/api/runs",
    f"/api/runs/{RUN_ID}",
    f"/api/runs/{RUN_ID}/data?series_representation=acquisition-v2",
    f"/api/runs/{RUN_ID}/events",
    "/api/metrics",
    "/api/metrics/od600",
    "/api/settings/default_timezone",
    "/api/settings",
    "/api/settings/timezone/default",
    "/api/docs/schema",
    "/api/docs/schema/tables",
    f"/api/runs/{RUN_ID}/ingestions",
    f"/api/ingestions/{RUN_ID}",
    f"/api/runs/{RUN_ID}/curation-actions",
    f"/api/runs/{RUN_ID}/curation-metrics",
    f"/api/runs/{RUN_ID}/flagged-points",
]


@pytest.fixture(scope="module")
def probe():
    application = FastAPI()
    application.include_router(app.router)
    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, app.exception_handlers[RateLimitExceeded])
    application.add_exception_handler(
        UnboundExecutionError, lambda request, error: JSONResponse({"reached": True})
    )
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    schema = MetaData()
    Table("runs", schema, Column("id", Integer, primary_key=True))
    schema.create_all(engine)
    application.state.docs_engine = engine
    yield application
    engine.dispose()


@pytest.mark.parametrize("path", PATHS)
def test_get_route_rejects_the_request_after_its_budget(
    path, probe, monkeypatch, principal_factory
):
    monkeypatch.setattr(docs, "engine", probe.state.docs_engine)
    monkeypatch.setattr(limiter, "enabled", True)
    actor = principal_factory("viewer", platform_roles=["admin"])
    monkeypatch.setattr(
        probe,
        "dependency_overrides",
        {
            require_auth: lambda: actor,
            get_authorization_context: lambda: actor,
            get_db: lambda: Session(),
            get_scientific_db: lambda: Session(),
        },
    )
    with TestClient(probe) as client:
        headers = {"X-Forwarded-For": f"198.51.100.{PATHS.index(path) + 1}"}
        budget = int(DATA_LIMIT.split("/", 1)[0])
        for _ in range(budget):
            response = client.get(path, headers=headers)
            assert response.status_code == 200, response.text
        refused = client.get(path, headers=headers)
        assert refused.status_code == 429
        assert refused.json() == {
            "detail": "Rate limit exceeded",
            "limit": f"{budget} per 1 minute",
        }
        assert refused.headers["retry-after"] == "60"
