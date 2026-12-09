"""Database enforcement of profile revision and channel-rule identity."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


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
    "(id, workspace_id, run_id, source_type, source_kind, source_profile_revision_id, channel_rules_revision_id) "
    "SELECT :source, workspace_id, id, 'csv_upload', 'timeseries', :revision, :revision "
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


def test_channel_rules_can_only_follow_revisions_of_the_same_profile_and_layout(migrated_engine):
    engine = migrated_engine
    run, source, plain = uuid4(), uuid4(), uuid4()
    profile, other_profile = uuid4(), uuid4()
    read, same_layout, new_layout, foreign = uuid4(), uuid4(), uuid4(), uuid4()
    with engine.begin() as connection:
        connection.execute(text(_RUN), {"run": run})
        _approved(connection, run, profile, read, 1, '{"layout": {"a": 1}}')
        connection.execute(text(_SOURCE), {"source": source, "run": run, "revision": read})
        connection.execute(text(_SOURCE), {"source": plain, "run": run, "revision": None})

    with engine.begin() as connection:
        pins = dict(
            connection.execute(
                text("SELECT id, channel_rules_revision_id FROM data_sources WHERE id IN (:a, :b)"),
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
    assert _refused(
        engine,
        "UPDATE data_sources SET source_profile_revision_id = :revision WHERE id = :id",
        {"revision": same_layout, "id": source},
    ) == ("23514", "data_source_interpretation_immutable")
    guard = ("23514", "data_source_channel_rules_revision")
    for revision in (new_layout, foreign):
        assert _refused(engine, _PIN, {"revision": revision, "source": source}) == guard
    assert _refused(engine, _PIN, {"revision": read, "source": plain})[0] == "23514"
    with engine.begin() as connection:
        connection.execute(text(_PIN), {"revision": same_layout, "source": source})


FINGERPRINT = "layout-v1:" + "c" * 64
SIGNATURE = '{"version": 1, "header": ["Time (h)", "pH"]}'
_DECIDE_SIGNED = (
    "UPDATE source_profile_revisions SET state = 'approved', decided_by = 'tester', "
    "decided_at = now(), approved_preview_digest = repeat('b', 64), "
    "layout_signature = CAST(:signature AS jsonb), layout_fingerprint = :fingerprint "
    "WHERE id = :id"
)
_SIGN_SOURCE = (
    "UPDATE data_sources SET layout_signature = CAST(:signature AS jsonb), "
    "layout_fingerprint = :fingerprint WHERE id = :id"
)


def test_a_sources_signature_requires_a_fingerprint_and_a_revision_cannot_gain_one(migrated_engine):
    engine = migrated_engine
    run, source, profile, proposed = uuid4(), uuid4(), uuid4(), uuid4()
    with engine.begin() as connection:
        connection.execute(text(_RUN), {"run": run})
        connection.execute(text(_PROFILE), {"profile": profile, "run": run, "name": "Reader"})
        connection.execute(text(_SOURCE), {"source": source, "run": run, "revision": None})
    signed = {"signature": SIGNATURE, "fingerprint": FINGERPRINT, "id": source}
    with engine.begin() as connection:
        connection.execute(text(_SIGN_SOURCE), signed)
        connection.execute(
            text(_REVISION),
            {"revision": proposed, "profile": profile, "number": 1, "body": '{"layout": {}}'},
        )
    assert _refused(engine, _SIGN_SOURCE, {**signed, "fingerprint": None}) == (
        "23514",
        "chk_data_sources_layout_fingerprint",
    )
    assert _refused(engine, _SIGN_SOURCE, {**signed, "fingerprint": "c" * 64})[0] == "23514"
    immutable = ("23514", "source_profile_revision_immutable")
    assert _refused(engine, _DECIDE_SIGNED, {**signed, "id": proposed}) == immutable
