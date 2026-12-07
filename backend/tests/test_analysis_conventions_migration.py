"""The conventions migration seeds a reproducible version and retains later history."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_downgrade_preserves_convention_history_beyond_the_seed(guarded_database):
    previous = "sample_corrections_20261205_01"
    target = prepared_target(guarded_database, "analysis_conventions", "head")
    engine = create_engine(target.migration_database_url)
    try:
        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.begin() as connection:
            digest = connection.scalar(
                text("SELECT document_digest FROM analysis_convention_versions WHERE version = 1")
            )
            assert digest == "f8e40b4b5980d22615df604289c6b251430f89c2bb295a7be1b8c2d0ca82664b"
            connection.execute(
                text("""
                INSERT INTO analysis_convention_versions
                    (version, document, document_digest, reason, actor_name)
                SELECT 3, document, document_digest, 'Approved again', 'Test reviewer'
                FROM analysis_convention_versions WHERE version = 2
            """)
            )

        refused = _alembic(target, "downgrade", previous)
        assert refused.returncode != 0
        assert "Analysis convention history requires a backup" in refused.stderr
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT reason FROM analysis_convention_versions WHERE version = 3")
                )
                == "Approved again"
            )
    finally:
        engine.dispose()
