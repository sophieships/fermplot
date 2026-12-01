"""Revision preview_job_kind_20261119_01 replaces the preview attempt table with preview jobs."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from tests.migration_fixtures import DIGEST, _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.preview_fixtures import _consume_on_first_poll, _post
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import _activate_plan
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "drop_affected_ids_20261116_01"

_ADMISSION = text(
    "INSERT INTO scientific_preparation_admissions (id, workspace_id, principal_id, token,"
    " expires_at) VALUES (:id, :workspace, :principal, :token, now() + interval '10 seconds')"
)
_OLD_PREVIEW = text(
    """
    INSERT INTO scientific_preview_attempts
        (admission_id, workspace_id, principal_id, principal_type, actor_name, credential_kind,
         experiment_id, run_id, token, request, request_digest, spec_digest,
         plan_registration_id, deadline_at)
    SELECT :admission, :workspace, :principal, 'user', 'Developer', 'development',
           :experiment, :run, :token, '{}'::jsonb, :digest, :digest,
           registration_id, now() + interval '10 seconds'
    FROM active_pilot_catalogue_plan
    """
)
_UNFINISHED = text("SELECT id FROM scientific_preparation_admissions WHERE finished_at IS NULL")
_TABLES = text(
    "SELECT to_regclass('public.scientific_preview_attempts') IS NOT NULL,"
    " to_regclass('public.response_previews') IS NOT NULL"
)


def _admission(connection) -> object:
    identity = uuid4()
    connection.execute(
        _ADMISSION,
        {
            "id": identity,
            "workspace": DEVELOPMENT_SANDBOX_ID,
            "principal": DEVELOPER_USER_ID,
            "token": uuid4(),
        },
    )
    return identity


def test_old_previews_go_their_admissions_finish_and_downgrade_restores_an_empty_table(
    previewable, guarded_database, migrated_engine, monkeypatch, tmp_path
):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.begin() as connection:
        held, free = _admission(connection), _admission(connection)
        stored = connection.execute(
            _OLD_PREVIEW,
            {
                "admission": held,
                "workspace": DEVELOPMENT_SANDBOX_ID,
                "principal": DEVELOPER_USER_ID,
                "experiment": previewable.experiment_id,
                "run": previewable.run_id,
                "token": uuid4(),
                "digest": DIGEST,
            },
        )
        assert stored.rowcount == 1

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    with migrated_engine.connect() as connection:
        assert connection.execute(_TABLES).one() == (False, True)
        assert connection.execute(_UNFINISHED).scalars().all() == [free]
        assert connection.execute(text("SELECT count(*) FROM response_previews")).scalar_one() == 0
    with migrated_engine.begin() as connection:
        connection.execute(text("DELETE FROM scientific_preparation_admissions"))

    _activate_plan(previewable.engine, previewable.catalogue)
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    delivered = _post(previewable)
    assert delivered.status_code == 200, delivered.text
    with migrated_engine.connect() as connection:
        assert connection.execute(text("SELECT kind, state, receipt_id FROM jobs")).all() == [
            ("preview", "succeeded", None)
        ]

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.connect() as connection:
        assert connection.execute(_TABLES).one() == (True, False)
        counts = connection.execute(
            text(
                "SELECT (SELECT count(*) FROM jobs), (SELECT count(*) FROM scientific_preview_attempts),"
                " (SELECT count(*) FROM scientific_preparation_admissions)"
            )
        ).one()
    assert counts == (0, 0, 0)
    with migrated_engine.begin() as connection:
        connection.execute(
            _OLD_PREVIEW,
            {
                "admission": _admission(connection),
                "workspace": DEVELOPMENT_SANDBOX_ID,
                "principal": DEVELOPER_USER_ID,
                "experiment": previewable.experiment_id,
                "run": previewable.run_id,
                "token": uuid4(),
                "digest": DIGEST,
            },
        )
    restored = _alembic(guarded_database, "upgrade", "head")
    assert restored.returncode == 0, restored.stderr
