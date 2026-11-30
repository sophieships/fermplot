"""Revision response_scale_20261116_01 declares each response's analysis scale, raw by default."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "staged_fingerprints_20261116_01"
SCALE_REVISION = "response_scale_20261116_01"

_EXPERIMENT = (
    "INSERT INTO experiments (id, workspace_id, name) "
    "SELECT :experiment, id, 'Scaled' FROM workspaces ORDER BY slug LIMIT 1"
)
_RESPONSE = (
    "INSERT INTO experiment_response_definitions "
    "(id, workspace_id, experiment_id, label, position, objective, is_primary) "
    "SELECT :response, workspace_id, id, :label, :position, 'descriptive', :position = 1 "
    "FROM experiments WHERE id = :experiment"
)
_DECLARE = "UPDATE experiment_response_definitions SET analysis_scale = :scale WHERE id = :id"


def _scales(engine) -> dict:
    with engine.connect() as connection:
        return dict(
            connection.execute(
                text("SELECT id, analysis_scale FROM experiment_response_definitions")
            ).all()
        )


def test_existing_responses_become_raw_and_only_raw_or_log_is_stored(guarded_database):
    target = prepared_target(guarded_database, "response_scale", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        experiment, existing, added = uuid4(), uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_EXPERIMENT), {"experiment": experiment})
            connection.execute(
                text(_RESPONSE),
                {"response": existing, "label": "Titer", "position": 1, "experiment": experiment},
            )

        upgrade = _alembic(target, "upgrade", SCALE_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _scales(engine) == {existing: "raw"}

        with engine.begin() as connection:
            connection.execute(
                text(_RESPONSE),
                {"response": added, "label": "Acetate", "position": 2, "experiment": experiment},
            )
            connection.execute(text(_DECLARE), {"scale": "log", "id": added})
        assert _scales(engine) == {existing: "raw", added: "log"}
        assert _refused(engine, _DECLARE, {"scale": "sqrt", "id": existing}) == (
            "23514",
            "chk_experiment_response_definitions_analysis_scale",
        )

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", SCALE_REVISION)
        assert again.returncode == 0, again.stderr
        assert _scales(engine) == {existing: "raw", added: "raw"}
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()
