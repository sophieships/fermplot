"""Application responses and engine sessions stay in UTC across database defaults."""

import sys
from uuid import uuid4

import pytest
from psycopg import sql
from sqlalchemy import create_engine, make_url, text

from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.db import pilot_catalogue
from app.db.database import engine
from app.db.engines import create_utc_engine
from app.workers.engine import create_worker_engine
from tests.artifact_fixtures import _created_artifact, _detail, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration


@pytest.fixture
def database_timezone(guarded_database):
    owner = create_engine(guarded_database.migration_database_url)
    database = sql.Identifier(guarded_database.target.database)

    def set_default(zone):
        with owner.begin() as connection:
            connection.exec_driver_sql(
                sql.SQL("ALTER DATABASE {} SET TimeZone = {}")
                .format(database, sql.Literal(zone))
                .as_string()
            )
        owner.dispose()
        engine.dispose()
        with owner.connect() as connection:
            assert connection.exec_driver_sql("SHOW TimeZone").scalar_one() == zone

    try:
        yield set_default
    finally:
        with owner.begin() as connection:
            connection.exec_driver_sql(
                sql.SQL("ALTER DATABASE {} RESET TimeZone").format(database).as_string()
            )
        owner.dispose()
        engine.dispose()


@pytest.mark.cold_start
@pytest.mark.core
def test_phase_bytes_artifact_hash_and_run_etag_ignore_database_timezone(
    series_study, database_timezone
):
    client = series_study.client
    run_id = str(series_study.run_ids[0])
    run_path = f"/api/runs/{run_id}"
    phase_path = f"{run_path}/phases"
    timestamp = "2025-02-19T20:00:00Z"
    database_timezone("UTC")
    created = client.post(
        phase_path,
        headers={"Idempotency-Key": str(uuid4())},
        json={"phase_type": "production", "start_ts_utc": timestamp},
    )
    assert created.status_code == 201, created.text
    spec = _timeseries_spec(series_study, include_phases=True)

    def read():
        phases = client.get(phase_path)
        run = client.get(run_path)
        assert phases.status_code == run.status_code == 200, (phases.text, run.text)
        artifact_id = _created_artifact(series_study, spec)
        materialization = _detail(series_study, artifact_id)["head_materialization"]
        payload = materialization["payload"]
        return (
            {
                "phase_bytes": phases.content,
                "payload_bytes": canonical_bytes(payload, ARTIFACT_V1),
                "payload_hash": materialization["payload_hash"],
                "run_etag": run.headers["ETag"],
            },
            payload["phases"][run_id][0]["start_ts_utc"],
        )

    utc, phase_start = read()
    assert phase_start == timestamp
    database_timezone("Asia/Kolkata")
    kolkata, _ = read()
    assert kolkata == utc


def test_worker_sessions_ignore_database_timezone(guarded_database, database_timezone):
    database_timezone("Asia/Kolkata")
    worker_engine = create_worker_engine(guarded_database.database_url)
    try:
        with worker_engine.connect() as connection:
            assert connection.execute(text("SHOW TimeZone")).scalar_one() == "UTC"
    finally:
        worker_engine.dispose()


def test_pilot_catalogue_cli_sessions_ignore_database_timezone(database_timezone, monkeypatch):
    database_timezone("Asia/Kolkata")

    def inspect_catalogue(cli_engine, _plan):
        with cli_engine.connect() as connection:
            assert connection.execute(text("SHOW TimeZone")).scalar_one() == "UTC"
        return {}

    monkeypatch.setattr(sys, "argv", ["pilot_catalogue"])
    monkeypatch.setattr(pilot_catalogue, "_inspect", inspect_catalogue)
    assert pilot_catalogue.main() == 0


@pytest.mark.parametrize("options_source", ["url", "environment"])
def test_factory_preserves_libpq_options_and_applies_utc_last(
    guarded_database, monkeypatch, options_source
):
    monkeypatch.setenv("PGOPTIONS", "-c lock_timeout=125ms -c TimeZone=Asia/Kolkata")
    url = make_url(guarded_database.database_url)
    if options_source == "url":
        url = url.update_query_dict({"options": "-c lock_timeout=250ms -c TimeZone=Asia/Kolkata"})
    factory_engine = create_utc_engine(
        url,
        connect_args={
            "application_name": "timezone-test",
            "options": "-c search_path=pg_catalog -c TimeZone=Pacific/Auckland",
        },
        options="-c statement_timeout=1234ms -c TimeZone=America/Los_Angeles",
    )
    try:
        with factory_engine.connect() as connection:
            assert connection.exec_driver_sql("SHOW TimeZone").scalar_one() == "UTC"
            assert connection.exec_driver_sql("SHOW lock_timeout").scalar_one() == (
                "250ms" if options_source == "url" else "125ms"
            )
            assert connection.exec_driver_sql("SHOW search_path").scalar_one() == "pg_catalog"
            assert connection.exec_driver_sql("SHOW statement_timeout").scalar_one() == "1234ms"
            assert (
                connection.exec_driver_sql("SHOW application_name").scalar_one() == "timezone-test"
            )
    finally:
        factory_engine.dispose()
