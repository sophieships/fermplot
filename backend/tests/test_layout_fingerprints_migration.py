"""Revision layout_fingerprints_20261115_01 stores a layout's fingerprint on sources and revisions."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "channel_rules_20261115_01"
FINGERPRINTS_REVISION = "layout_fingerprints_20261115_01"
FINGERPRINT = "layout-v1:" + "c" * 64
SIGNATURE = '{"version": 1, "header": ["Time (h)", "pH"]}'

_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'profiled', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_PROFILE = (
    "INSERT INTO source_profiles (id, workspace_id, name, created_by) "
    "SELECT :profile, workspace_id, 'Reader', 'tester' FROM runs WHERE id = :run"
)
_REVISION = (
    "INSERT INTO source_profile_revisions "
    "(id, workspace_id, profile_id, revision_number, body, proposed_by, example_sha256) "
    "SELECT :revision, workspace_id, id, :number, '{\"layout\": {}}', 'tester', repeat('a', 64) "
    "FROM source_profiles WHERE id = :profile"
)
_DECIDE_SIGNED = (
    "UPDATE source_profile_revisions SET state = 'approved', decided_by = 'tester', "
    "decided_at = now(), approved_preview_digest = repeat('b', 64), "
    "layout_signature = CAST(:signature AS jsonb), layout_fingerprint = :fingerprint "
    "WHERE id = :id"
)
_APPROVE = (
    "UPDATE source_profile_revisions SET state = 'approved', decided_by = 'tester', "
    "decided_at = now(), approved_preview_digest = repeat('b', 64) WHERE id = :revision"
)
_SOURCE = (
    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind) "
    "SELECT :source, workspace_id, id, 'csv_upload', 'timeseries' FROM runs WHERE id = :run"
)
_SIGN_SOURCE = (
    "UPDATE data_sources SET layout_signature = CAST(:signature AS jsonb), "
    "layout_fingerprint = :fingerprint WHERE id = :id"
)


def _pairs(engine, table: str, ids: list) -> dict:
    with engine.connect() as connection:
        return {
            row.id: (row.layout_signature, row.layout_fingerprint)
            for row in connection.execute(
                text(
                    f"SELECT id, layout_signature, layout_fingerprint FROM {table} "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": ids},
            )
        }


def test_existing_rows_keep_no_fingerprint_and_a_revisions_fingerprint_is_frozen(
    guarded_database,
):
    target = prepared_target(guarded_database, "layout_fingerprints", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        run, source, profile = uuid4(), uuid4(), uuid4()
        approved, proposed = uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_RUN), {"run": run})
            connection.execute(text(_PROFILE), {"profile": profile, "run": run})
            connection.execute(
                text(_REVISION), {"revision": approved, "profile": profile, "number": 1}
            )
            connection.execute(text(_APPROVE), {"revision": approved})
            connection.execute(text(_SOURCE), {"source": source, "run": run})

        upgrade = _alembic(target, "upgrade", FINGERPRINTS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        assert _pairs(engine, "data_sources", [source]) == {source: (None, None)}
        assert _pairs(engine, "source_profile_revisions", [approved]) == {approved: (None, None)}

        signed = {"signature": SIGNATURE, "fingerprint": FINGERPRINT, "id": source}
        with engine.begin() as connection:
            connection.execute(text(_SIGN_SOURCE), signed)
            connection.execute(
                text(_REVISION), {"revision": proposed, "profile": profile, "number": 2}
            )
        assert _refused(engine, _SIGN_SOURCE, {**signed, "fingerprint": None}) == (
            "23514",
            "chk_data_sources_layout_fingerprint",
        )
        assert _refused(engine, _SIGN_SOURCE, {**signed, "fingerprint": "c" * 64})[0] == "23514"
        immutable = ("23514", "source_profile_revision_immutable")
        assert _refused(engine, _DECIDE_SIGNED, {**signed, "id": proposed}) == immutable

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", FINGERPRINTS_REVISION)
        assert again.returncode == 0, again.stderr
        assert _pairs(engine, "data_sources", [source]) == {source: (None, None)}
    finally:
        engine.dispose()
