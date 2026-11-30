"""Revision artifact_job_kind_20261116_01 moves each materialization request onto a job."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.artifact_graph_fixtures import _seed_domain, _write_graph
from tests.migration_fixtures import (
    DIGEST,
    _alembic,
    _refused,
    prepared_target,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

PREVIOUS_REVISION = "jobs_table_20261116_01"
REVISION = "artifact_job_kind_20261116_01"

_INSERT_RECEIPT = text(
    """
    INSERT INTO command_receipts (
        id, workspace_id, principal_id, principal_type, operation, idempotency_key,
        request_hash, status_code, result_kind, result_id, result_record_revision
    ) VALUES (
        :id, :workspace_id, :principal_id, 'user', 'artifacts.refresh', :key,
        :digest, 202, 'artifact_request', :request_id, 1
    )
    """
)
_INSERT_REQUEST = """
    INSERT INTO artifact_materialization_requests (
        id, workspace_id, artifact_id, target_version_id, expected_head_materialization_id,
        kind, request_digest, intent, receipt_id, principal_id, principal_type, actor_name,
        credential_kind, state, attempt_count, control_revision, cancel_requested_at,
        finished_at, failure_code, materialization_id
    ) VALUES (
        :id, :workspace_id, :artifact_id, :version_id, :materialization_id,
        'timeseries:v1', :digest, '{{}}', :receipt_id, :principal_id, 'user', 'Synthetic author',
        'development', :state, :attempts, :revision, {cancelled}, {finished}, :failure,
        {published}
    )
"""
_INSERT_ATTEMPT = text(
    """
    WITH admission AS (
        INSERT INTO scientific_preparation_admissions
            (workspace_id, principal_id, token, expires_at)
        SELECT workspace_id, principal_id, uuid_generate_v4(), now() + interval '1 hour'
          FROM artifact_materialization_requests WHERE id = :request_id
        RETURNING id, workspace_id
    )
    INSERT INTO artifact_materialization_attempts (
        workspace_id, request_id, admission_id, attempt_number, token,
        service_instance_id, host_boot_id, pid_namespace_inode, supervisor_pid,
        supervisor_start_ticks, claimed_at, sql_deadline_at, wall_deadline_at,
        lease_expires_at, heartbeat_at
    )
    SELECT admission.workspace_id, :request_id, admission.id, 1, uuid_generate_v4(),
        uuid_generate_v4(), uuid_generate_v4(), 4026531836, 4243, 7,
        now() - interval '1 minute', now() + interval '1 hour', now() + interval '2 hours',
        now() + interval '5 minutes', now()
      FROM admission
    """
)
_STORED = {
    "queued": {"state": "queued"},
    "running": {"state": "running", "attempts": 1, "revision": 2, "held": True},
    "running_cancelled": {"state": "running", "attempts": 1, "revision": 3, "cancelled": True},
    "running_at_limit": {"state": "running", "attempts": 3, "revision": 6},
    "succeeded": {"state": "succeeded", "attempts": 1, "revision": 3, "published": True},
    "supervisor_lost": {
        "state": "failed",
        "attempts": 3,
        "revision": 7,
        "failure": "supervisor_lost",
    },
    "cancelled": {"state": "cancelled", "revision": 2, "cancelled": True},
}
_MOVED = {
    "queued": ("queued", 0, 0, None),
    "running": ("queued", 1, 1, None),
    "running_cancelled": ("cancelled", 1, 2, None),
    "running_at_limit": ("failed", 3, 5, "lease_expired"),
    "succeeded": ("succeeded", 1, 2, None),
    "supervisor_lost": ("failed", 3, 6, "lease_expired"),
    "cancelled": ("cancelled", 0, 1, None),
}


def _seed_request(
    connection,
    graph,
    *,
    state,
    attempts=0,
    revision=1,
    cancelled=False,
    failure=None,
    published=False,
    held=False,
):
    _write_graph(connection, graph, dedup_key=uuid4().hex * 2)
    request_id, receipt_id = uuid4(), uuid4()
    connection.execute(
        _INSERT_RECEIPT,
        {
            "id": receipt_id,
            "workspace_id": graph.workspace_id,
            "principal_id": graph.principal_id,
            "key": str(uuid4()),
            "digest": DIGEST,
            "request_id": request_id,
        },
    )
    terminal = state in ("succeeded", "failed", "cancelled")
    connection.execute(
        text(
            _INSERT_REQUEST.format(
                cancelled="now()" if cancelled else "NULL",
                finished="now()" if terminal else "NULL",
                published=":materialization_id" if published else "NULL",
            )
        ),
        {
            "id": request_id,
            "workspace_id": graph.workspace_id,
            "artifact_id": graph.artifact_id,
            "version_id": graph.version_id,
            "materialization_id": graph.materialization_id,
            "digest": DIGEST,
            "receipt_id": receipt_id,
            "principal_id": graph.principal_id,
            "state": state,
            "attempts": attempts,
            "revision": revision,
            "failure": failure,
        },
    )
    if held:
        connection.execute(_INSERT_ATTEMPT, {"request_id": request_id})
    return request_id


def _seed_all(engine):
    with engine.begin() as connection:
        domain = _seed_domain(connection)
        return {
            name: _seed_request(
                connection,
                type(domain)(domain.workspace_id, domain.run_id, domain.acquisition_id),
                **stored,
            )
            for name, stored in _STORED.items()
        }


_JOB = text(
    "SELECT state, attempt_count, control_revision, error_code FROM jobs"
    " WHERE id = :id AND kind = 'artifact_materialization'"
    " AND (finished_at IS NOT NULL) = (state <> 'queued')"
)


def test_each_stored_request_moves_to_the_job_its_state_maps_to(guarded_database):
    target = prepared_target(guarded_database, "artifact_job_kind", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        requests = _seed_all(engine)

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            jobs = {
                name: tuple(connection.execute(_JOB, {"id": request_id}).one())
                for name, request_id in requests.items()
            }
            held = connection.execute(
                text(
                    "SELECT count(*) FROM scientific_preparation_admissions"
                    " WHERE finished_at IS NULL"
                )
            ).scalar_one()
        assert jobs == _MOVED
        assert held == 0
        refusals = [
            _refused(
                engine,
                "UPDATE artifact_materialization_requests SET materialization_id ="
                " expected_head_materialization_id WHERE id = :id",
                {"id": requests["queued"]},
            ),
            _refused(
                engine,
                "UPDATE artifact_materialization_requests SET request_digest = :digest"
                " WHERE id = :id",
                {"id": requests["queued"], "digest": "c" * 64},
            ),
            _refused(
                engine,
                "DELETE FROM artifact_materialization_requests WHERE id = :id",
                {"id": requests["cancelled"]},
            ),
            _refused(
                engine,
                "UPDATE jobs SET state = 'cancelled', cancel_requested_at = now(),"
                " finished_at = now(), control_revision = control_revision + 1 WHERE id = :id",
                {"id": requests["succeeded"]},
            ),
        ]
        assert [refusal[0] for refusal in refusals] == ["23514"] * 4

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode != 0
        assert "restore a verified backup" in downgraded.stderr
    finally:
        engine.dispose()


def test_an_empty_database_downgrades_and_upgrades_again(guarded_database):
    target = prepared_target(guarded_database, "artifact_job_kind_empty", REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        requests = _seed_all(engine)

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            jobs = set(connection.execute(text("SELECT id FROM jobs")).scalars())
        assert jobs == set(requests.values())
    finally:
        engine.dispose()
