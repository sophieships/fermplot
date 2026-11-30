"""Revision channel_rules_20261115_01 pins each profiled source's rules to its own revision."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "source_file_splits_20261115_01"
RULES_REVISION = "channel_rules_20261115_01"

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'profiled', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_PROFILE = (
    "INSERT INTO source_profiles (id, workspace_id, name, created_by) "
    "SELECT :profile, workspace_id, :name, 'tester' FROM runs WHERE id = :run"
)
_REVISION = (
    "INSERT INTO source_profile_revisions "
    "(id, workspace_id, profile_id, revision_number, body, proposed_by, example_sha256) "
    "SELECT :revision, workspace_id, id, :number, :body, 'tester', repeat('a', 64) "
    "FROM source_profiles WHERE id = :profile"
)
_APPROVE = (
    "UPDATE source_profile_revisions SET state = 'approved', decided_by = 'tester', "
    "decided_at = now(), approved_preview_digest = repeat('b', 64) WHERE id = :revision"
)
_SOURCE = (
    "INSERT INTO data_sources "
    "(id, workspace_id, run_id, source_type, source_kind, source_profile_revision_id) "
    "SELECT :source, workspace_id, id, 'csv_upload', 'timeseries', :revision "
    "FROM runs WHERE id = :run"
)
_PIN = "UPDATE data_sources SET channel_rules_revision_id = :revision WHERE id = :source"


def _approved(connection, run, profile, revision, number, body, name="Reader") -> None:
    if number == 1:
        connection.execute(text(_PROFILE), {"profile": profile, "run": run, "name": name})
    connection.execute(
        text(_REVISION),
        {"revision": revision, "profile": profile, "number": number, "body": body},
    )
    connection.execute(text(_APPROVE), {"revision": revision})


def test_a_profiled_source_is_pinned_to_the_revision_it_was_read_under_and_no_other_layout(
    guarded_database,
):
    target = prepared_target(guarded_database, "channel_rules", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        run, source, plain = uuid4(), uuid4(), uuid4()
        profile, other_profile = uuid4(), uuid4()
        read, same_layout, new_layout, foreign = uuid4(), uuid4(), uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_RUN), {"run": run})
            _approved(connection, run, profile, read, 1, '{"layout": {"a": 1}}')
            connection.execute(text(_SOURCE), {"source": source, "run": run, "revision": read})
            connection.execute(text(_SOURCE), {"source": plain, "run": run, "revision": None})

        upgrade = _alembic(target, "upgrade", RULES_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.begin() as connection:
            pins = dict(
                connection.execute(
                    text(
                        "SELECT id, channel_rules_revision_id FROM data_sources WHERE id IN (:a, :b)"
                    ),
                    {"a": source, "b": plain},
                ).all()
            )
            _approved(
                connection,
                run,
                profile,
                same_layout,
                2,
                '{"channels": {"Temp.SP": {"action": "ignore", "reason": "setpoint"}}, '
                '"layout": {"a": 1}}',
            )
            _approved(connection, run, profile, new_layout, 3, '{"layout": {"a": 2}}')
            _approved(connection, run, other_profile, foreign, 1, '{"layout": {"a": 1}}', "Other")
        assert pins == {source: read, plain: None}
        guard = ("23514", "data_source_channel_rules_revision")
        for revision in (new_layout, foreign):
            assert _refused(engine, _PIN, {"revision": revision, "source": source}) == guard
        assert _refused(engine, _PIN, {"revision": read, "source": plain})[0] == "23514"
        with engine.begin() as connection:
            connection.execute(text(_PIN), {"revision": same_layout, "source": source})

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", RULES_REVISION)
        assert again.returncode == 0, again.stderr
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT channel_rules_revision_id FROM data_sources WHERE id = :id"),
                    {"id": source},
                ).scalar_one()
                == read
            )
    finally:
        engine.dispose()
