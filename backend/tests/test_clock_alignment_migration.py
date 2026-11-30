"""Revision clock_alignment_20261115_01 adds declared clock alignments without touching sources."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "metric_quantity_20261115_01"
ALIGNMENT_REVISION = "clock_alignment_20261115_01"

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'elapsed', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_SOURCE = (
    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, origin_provenance) "
    "SELECT :source, workspace_id, id, 'csv_upload', :provenance FROM runs WHERE id = :run"
)
_ALIGN = (
    "INSERT INTO source_clock_alignments "
    "(workspace_id, run_id, data_source_id, kind, principal_id, actor_name, declared_at) "
    "SELECT workspace_id, run_id, id, 'run_zero', :principal, 'tester', now() "
    "FROM data_sources WHERE id = :source"
)


def test_sources_survive_the_upgrade_and_only_an_elapsed_time_source_aligns(guarded_database):
    target = prepared_target(guarded_database, "clock_alignment", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        run, relative, absolute = uuid4(), uuid4(), uuid4()
        sources = [(relative, "relative_frame"), (absolute, None)]
        with engine.begin() as connection:
            connection.execute(text(_RUN), {"run": run})
            for source, provenance in sources:
                connection.execute(
                    text(_SOURCE), {"source": source, "run": run, "provenance": provenance}
                )

        upgrade = _alembic(target, "upgrade", ALIGNMENT_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as connection:
            stored = connection.execute(
                text("SELECT id, origin_provenance FROM data_sources WHERE run_id = :run"),
                {"run": run},
            ).all()
            assert sorted(stored, key=str) == sorted(sources, key=str)
            connection.execute(text(_ALIGN), {"source": relative, "principal": uuid4()})
        refused = _refused(engine, _ALIGN, {"source": absolute, "principal": uuid4()})
        assert refused[0] == "23514"

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", ALIGNMENT_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM source_clock_alignments")
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()
