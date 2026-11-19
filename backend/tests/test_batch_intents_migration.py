"""Revision batch_intents_20261116_01 lets a batch's receipt carry its planned-unit intents."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "source_file_batches_20261116_01"
INTENTS_REVISION = "batch_intents_20261116_01"


def _accepts_batches(engine) -> bool:
    with engine.connect() as connection:
        source = connection.execute(
            text("SELECT prosrc FROM pg_proc WHERE proname = :name"),
            {"name": "fermplot_check_upload_destination_receipt"},
        ).scalar_one()
    return "source_files.batch" in source


def test_the_intent_receipt_check_accepts_a_batch_and_downgrades(guarded_database):
    target = prepared_target(guarded_database, "batch_intents", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        assert not _accepts_batches(engine)
        upgrade = _alembic(target, "upgrade", INTENTS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _accepts_batches(engine)

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert not _accepts_batches(engine)
        again = _alembic(target, "upgrade", INTENTS_REVISION)
        assert again.returncode == 0, again.stderr
    finally:
        engine.dispose()
