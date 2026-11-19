"""Revision assay_censoring_20261118_01 lets an assay result mark its value as a bound."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, alembic_config, prepared_target

pytestmark = pytest.mark.integration

_LINEAGE = (
    "INSERT INTO measurement_types (id, code, name) "
    "VALUES (:metric, 'censoring_probe', 'Censoring probe');"
    "INSERT INTO runs (id, workspace_id, name) "
    "SELECT :run, id, 'Censoring migration' FROM workspaces ORDER BY slug LIMIT 1;"
    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours) "
    "VALUES (:sample, :run, 'S-1', 0)"
)
_RESULT = (
    "INSERT INTO assay_results (id, sample_id, run_id, measurement_type_id, value_numeric, "
    "value_text) VALUES (:id, :sample, :run, :metric, :numeric, :text)"
)
_CENSOR = "UPDATE assay_results SET censoring = :censoring WHERE id = :id"


def _revisions(target) -> tuple[str, str]:
    """Return the censoring revision and its parent, found by file name."""
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script for script in scripts.walk_revisions() if script.path.endswith("_assay_censoring.py")
    ]
    return script.revision, script.down_revision


def _censoring(engine) -> dict:
    with engine.connect() as connection:
        return dict(connection.execute(text("SELECT id, censoring FROM assay_results")).all())


def test_existing_results_stay_measured_and_only_a_numeric_bound_is_censored(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "assay_censoring", previous)
    engine = create_engine(target.migration_database_url)
    try:
        ids = {"metric": uuid4(), "run": uuid4(), "sample": uuid4()}
        bound, pending = uuid4(), uuid4()
        with engine.begin() as connection:
            for statement in _LINEAGE.split(";"):
                connection.execute(text(statement), ids)
            connection.execute(text(_RESULT), {**ids, "id": bound, "numeric": 10.04, "text": None})
            connection.execute(text(_RESULT), {**ids, "id": pending, "numeric": None, "text": "?"})

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _censoring(engine) == {bound: None, pending: None}

        with engine.begin() as connection:
            connection.execute(text(_CENSOR), {"censoring": "left", "id": bound})
        assert _censoring(engine) == {bound: "left", pending: None}
        for censoring, result in (("right", pending), ("above", bound)):
            assert _refused(engine, _CENSOR, {"censoring": censoring, "id": result}) == (
                "23514",
                "chk_assay_results_censoring",
            )

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", revision)
        assert again.returncode == 0, again.stderr
        assert _censoring(engine) == {bound: None, pending: None}
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()
