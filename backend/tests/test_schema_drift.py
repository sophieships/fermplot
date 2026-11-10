"""The models and the migrated schema describe the same database."""

import pytest
from alembic import command
from sqlalchemy import create_engine

from app.db.workspace_readiness import assert_workspace_schema_ready
from tests.migration_fixtures import alembic_config

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_head_is_ready_and_has_no_modeled_drift(guarded_database):
    database_url = guarded_database.migration_database_url
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            assert_workspace_schema_ready(connection)
        command.check(alembic_config(database_url))
    finally:
        engine.dispose()
