"""Adding and removing the treatment comparison artifact kind."""

import pytest
from sqlalchemy import create_engine, text

from tests.artifact_graph_fixtures import _seed_domain, _write_graph
from tests.migration_fixtures import _alembic, prepared_target

_PREVIOUS = "retired_shapes_20261230"
_REVISION = "treatment_comparison_20261230"


@pytest.mark.integration
def test_the_kind_can_be_removed_only_while_no_comparison_is_saved(guarded_database):
    target = prepared_target(guarded_database, "treatment_comparison", _REVISION)
    for command, revision in (("downgrade", _PREVIOUS), ("upgrade", _REVISION)):
        moved = _alembic(target, command, revision)
        assert moved.returncode == 0, moved.stderr
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as db:
            _write_graph(db, _seed_domain(db), kind="treatment_comparison:v1")

        refused = _alembic(target, "downgrade", _PREVIOUS)

        assert refused.returncode != 0
        assert "Cannot downgrade with saved treatment comparisons" in refused.stderr
        with engine.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == _REVISION
            assert db.scalars(text("SELECT kind FROM artifacts")).all() == [
                "treatment_comparison:v1"
            ]
    finally:
        engine.dispose()
