"""Startup must refuse a database whose global metric catalog is empty."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from app.db.workspace_readiness import (
    WorkspaceReadinessError,
    assert_metric_catalog_seeded,
    metric_catalog_size,
)


@pytest.fixture
def catalog_connection():
    """A throwaway database holding only the table the check reads."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.connect() as connection:
        connection.execute(text("CREATE TABLE measurement_types (code TEXT PRIMARY KEY)"))
        yield connection
    engine.dispose()


def test_empty_catalog_is_fatal(catalog_connection):
    """An empty catalog would let every ingestion normalize nothing."""
    with pytest.raises(WorkspaceReadinessError) as excinfo:
        assert_metric_catalog_seeded(catalog_connection)

    assert "app.db.seeds.runner metrics" in str(excinfo.value)


def test_seeded_catalog_reports_its_size(catalog_connection):
    """The check returns the count so startup can log it."""
    catalog_connection.execute(
        text("INSERT INTO measurement_types (code) VALUES ('ph'), ('do')")
    )

    assert metric_catalog_size(catalog_connection) == 2
    assert assert_metric_catalog_seeded(catalog_connection) == 2
