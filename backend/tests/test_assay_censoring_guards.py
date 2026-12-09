"""Database enforcement of assay censoring."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

_LINEAGE = (
    "INSERT INTO measurement_types (id, code, name) "
    "VALUES (:metric, 'censoring_probe', 'Censoring probe');"
    "INSERT INTO runs (id, workspace_id, name) "
    "SELECT :run, id, 'Censoring run' FROM workspaces ORDER BY slug LIMIT 1;"
    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours) "
    "VALUES (:sample, :run, 'S-1', 0)"
)
_RESULT = (
    "INSERT INTO assay_results (id, sample_id, run_id, measurement_type_id, value_numeric, "
    "value_text) VALUES (:id, :sample, :run, :metric, :numeric, :text)"
)
_CENSOR = "UPDATE assay_results SET censoring = :censoring WHERE id = :id"


def _censoring(engine) -> dict:
    with engine.connect() as connection:
        return dict(connection.execute(text("SELECT id, censoring FROM assay_results")).all())


def test_only_a_numeric_assay_bound_can_be_censored(migrated_engine):
    engine = migrated_engine
    ids = {"metric": uuid4(), "run": uuid4(), "sample": uuid4()}
    bound, pending = uuid4(), uuid4()
    with engine.begin() as connection:
        for statement in _LINEAGE.split(";"):
            connection.execute(text(statement), ids)
        connection.execute(text(_RESULT), {**ids, "id": bound, "numeric": 10.04, "text": None})
        connection.execute(text(_RESULT), {**ids, "id": pending, "numeric": None, "text": "?"})

    assert _censoring(engine) == {bound: None, pending: None}

    with engine.begin() as connection:
        connection.execute(text(_CENSOR), {"censoring": "left", "id": bound})
    assert _censoring(engine) == {bound: "left", pending: None}
    for censoring, result in (("right", pending), ("above", bound)):
        assert _refused(engine, _CENSOR, {"censoring": censoring, "id": result}) == (
            "23514",
            "chk_assay_results_censoring",
        )
