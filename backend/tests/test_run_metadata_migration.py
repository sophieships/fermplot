"""Run metadata across the corpus profile migration."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

_PREVIOUS = "service_principal_keys_20261208"


@pytest.mark.integration
def test_corpus_run_keeps_its_site_and_regains_an_empty_profile_on_downgrade(guarded_database):
    target = prepared_target(guarded_database, "run_metadata", _PREVIOUS)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as db:
            run_id = db.scalar(
                text("""
                    INSERT INTO runs (workspace_id, name, metadata)
                    SELECT id, 'Corpus run',
                           '{"synthetic": true, "site": "Pilot", "anomaly_profile": "pathology"}'
                    FROM workspaces ORDER BY id LIMIT 1 RETURNING id
                """)
            )
        parameters = {"id": run_id}
        upgraded = _alembic(target, "upgrade", "run_anomaly_profile_20261209")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as db:
            assert (
                db.scalar(text("SELECT metadata ->> 'site' FROM runs WHERE id = :id"), parameters)
                == "Pilot"
            )

        downgraded = _alembic(target, "downgrade", _PREVIOUS)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as db:
            assert db.scalar(text("SELECT metadata FROM runs WHERE id = :id"), parameters) == {
                "synthetic": True,
                "site": "Pilot",
                "anomaly_profile": None,
            }
    finally:
        engine.dispose()
