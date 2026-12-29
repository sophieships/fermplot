"""Startup must refuse a database whose global metric catalog is empty."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.workspace_readiness import (
    WorkspaceReadinessError,
    assert_metric_catalog_seeded,
    metric_catalog_size,
)
from app.models.domain import MeasurementType

pytestmark = [pytest.mark.integration, pytest.mark.core]


@pytest.fixture
def catalog_connection(guarded_database):
    """A connection that sees the seeded metric catalog emptied."""
    engine = create_engine(guarded_database.migration_database_url)
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM measurement_types"))
        yield connection
    engine.dispose()


def test_empty_catalog_is_fatal(catalog_connection):
    with pytest.raises(WorkspaceReadinessError) as excinfo:
        assert_metric_catalog_seeded(catalog_connection)

    assert "app.db.seeds.runner metrics" in str(excinfo.value)


def test_seeded_catalog_reports_its_size(catalog_connection):
    with Session(catalog_connection) as db:
        db.add_all([MeasurementType(code="ph", name="pH"), MeasurementType(code="do", name="DO")])
        db.flush()

    assert metric_catalog_size(catalog_connection) == 2
    assert assert_metric_catalog_seeded(catalog_connection) == 2
