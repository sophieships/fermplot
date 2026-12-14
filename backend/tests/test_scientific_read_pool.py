"""Concurrent authenticated requests with a bounded PostgreSQL pool."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import database as database_module
from tests.unit_resolution_support import create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth


@pytest.mark.core
@pytest.mark.integration
def test_concurrent_snapshot_requests_share_a_single_connection(
    guarded_database, monkeypatch, client, ingest_auth
):
    run_id = create_run("Concurrent reads")
    engine = create_engine(
        guarded_database.database_url, pool_size=1, max_overflow=0, pool_timeout=2
    )
    monkeypatch.setattr(database_module, "engine", engine)
    monkeypatch.setattr(database_module, "SessionLocal", sessionmaker(bind=engine, autoflush=False))
    paths = [
        f"/api/runs/{run_id}",
        f"/api/runs/summary?ids={run_id}",
        f"/api/runs/{run_id}/export?include=metadata",
    ]
    try:
        with ThreadPoolExecutor(max_workers=len(paths)) as executor:
            reads = [
                executor.submit(client.get, path, headers={"Authorization": ingest_auth})
                for path in paths
            ]
            detail, summary, export = [read.result() for read in reads]
        assert detail.json()["name"] == "Concurrent reads"
        assert [row["run_id"] for row in summary.json()["runs"]] == [run_id]
        assert export.status_code == 200
    finally:
        engine.dispose()
