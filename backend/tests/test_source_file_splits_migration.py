"""Revision source_file_splits_20261115_01 records splits and lets their receipt carry intents."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "source_profiles_20261115_01"
SPLITS_REVISION = "source_file_splits_20261115_01"
INTENT_RECEIPT = "ingestion_upload_destinations_receipt_id_fkey"


def _schema(connection) -> tuple[bool, str]:
    table = connection.execute(text("SELECT to_regclass('public.source_file_split_series')"))
    referenced = connection.execute(
        text("SELECT confrelid::regclass::text FROM pg_constraint WHERE conname = :name"),
        {"name": INTENT_RECEIPT},
    )
    return table.scalar_one() is not None, referenced.scalar_one()


def test_the_split_table_and_the_intent_receipt_key_upgrade_and_downgrade(guarded_database):
    target = prepared_target(guarded_database, "source_file_splits", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.connect() as connection:
            assert _schema(connection) == (False, "command_receipts")

        upgrade = _alembic(target, "upgrade", SPLITS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert _schema(connection) == (True, "command_receipt_experiments")

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            assert _schema(connection) == (False, "command_receipts")

        again = _alembic(target, "upgrade", SPLITS_REVISION)
        assert again.returncode == 0, again.stderr
    finally:
        engine.dispose()
