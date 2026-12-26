"""Concurrent authenticated requests with a bounded PostgreSQL pool."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.request_logging import current_request_id
from app.db import database as database_module
from tests.unit_resolution_support import create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth


@pytest.mark.core
@pytest.mark.integration
def test_concurrent_snapshot_requests_share_a_single_connection(
    guarded_database, monkeypatch, client, ingest_auth
):
    run_id = create_run("Concurrent reads")
    # Concurrent requests can wait several seconds for the pool under coverage (#1009).
    engine = create_engine(guarded_database.database_url, pool_size=1, max_overflow=0)
    monkeypatch.setattr(database_module, "engine", engine)
    monkeypatch.setattr(database_module, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    paths = [
        f"/api/runs/{run_id}",
        f"/api/runs/summary?ids={run_id}",
        f"/api/runs/{run_id}/export?include=metadata",
    ]
    first_checkout = Barrier(len(paths), timeout=30)
    holding: dict[str, bool] = {}
    connect = engine.pool.connect

    def checked_connect():
        request_id = current_request_id()
        assert request_id
        if request_id not in holding:
            first_checkout.wait()
        # A nested acquisition would block before the checkout event fires.
        assert not holding.get(request_id), "request still holds the only connection"
        connection = connect()
        holding[request_id] = True
        return connection

    @event.listens_for(engine, "checkin")
    def release(*_):
        holding[current_request_id()] = False

    monkeypatch.setattr(engine.pool, "connect", checked_connect)
    try:
        with ThreadPoolExecutor(max_workers=len(paths)) as executor:
            reads = [
                executor.submit(client.get, path, headers={"Authorization": ingest_auth})
                for path in paths
            ]
            detail, summary, export = [read.result() for read in reads]
        for response in (detail, summary, export):
            assert response.status_code == 200, (response.url, response.text)
        assert not any(holding.values())
        assert detail.json()["name"] == "Concurrent reads"
        assert [row["run_id"] for row in summary.json()["runs"]] == [run_id]
    finally:
        engine.dispose()
