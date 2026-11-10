"""Revision artifact_attempt_20261107_01 holds artifact attempts to the response attempt rules."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import (
    DIGEST,
    _alembic,
    _refused,
    _seed_domain,
    _write_graph,
    prepared_target,
)
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = [pytest.mark.integration, pytest.mark.core]

PREVIOUS_REVISION = "corpus_limited_20261107_01"
REVISION = "artifact_attempt_20261107_01"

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
_INSERT_REQUEST = text(
    """
    INSERT INTO artifact_materialization_requests (
        id, workspace_id, artifact_id, target_version_id, expected_head_materialization_id,
        kind, request_digest, intent, receipt_id, principal_id, principal_type, actor_name,
        credential_kind, state, attempt_count
    ) VALUES (
        :id, :workspace_id, :artifact_id, :version_id, :materialization_id,
        'timeseries:v1', :digest, '{}', :receipt_id, :principal_id, 'user', 'Synthetic author',
        'development', 'running', 1
    )
    """
)
_INSERT_ATTEMPT = """
    WITH admission AS (
        INSERT INTO scientific_preparation_admissions
            (workspace_id, principal_id, token, expires_at)
        SELECT workspace_id, principal_id, uuid_generate_v4(), now() + interval '1 hour'
          FROM artifact_materialization_requests WHERE id = :request_id
        RETURNING id, workspace_id
    )
    INSERT INTO artifact_materialization_attempts (
        id, workspace_id, request_id, admission_id, attempt_number, token,
        service_instance_id, host_boot_id, pid_namespace_inode, supervisor_pid,
        supervisor_start_ticks, claimed_at, sql_deadline_at, wall_deadline_at,
        lease_expires_at, heartbeat_at, cancel_requested_at, finished_at, terminal_reason,
        exit_confirmed_at, released_at
    )
    SELECT :id, admission.workspace_id, :request_id, admission.id, :number, uuid_generate_v4(),
        uuid_generate_v4(), uuid_generate_v4(), 4026531836, 4243, 7,
        now() - interval '1 minute', now() + interval '1 hour', now() + interval '2 hours',
        now() + interval '5 minutes', now(), {cancelled}, {finished}, {reason},
        {finished}, {released}
      FROM admission
"""


def _attempt(*, cancelled=False, finished=False, released=False):
    moment = "now()"
    return text(
        _INSERT_ATTEMPT.format(
            cancelled=moment if cancelled else "NULL",
            finished=moment if finished or released else "NULL",
            reason="'supervisor_lost'" if finished or released else "NULL",
            released=moment if released else "NULL",
        )
    )


def _seed_request(engine):
    with engine.begin() as connection:
        graph = _seed_domain(connection)
        _write_graph(connection, graph)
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
        connection.execute(
            _INSERT_REQUEST,
            {
                "id": request_id,
                "workspace_id": graph.workspace_id,
                "artifact_id": graph.artifact_id,
                "version_id": graph.version_id,
                "materialization_id": graph.materialization_id,
                "digest": DIGEST,
                "receipt_id": receipt_id,
                "principal_id": graph.principal_id,
            },
        )
    return request_id


def _insert_attempt(engine, request_id, number, **state):
    attempt_id = uuid4()
    with engine.begin() as connection:
        connection.execute(
            _attempt(**state), {"id": attempt_id, "request_id": request_id, "number": number}
        )
    return attempt_id


def _attempt_ids(engine):
    with engine.connect() as connection:
        return set(
            connection.execute(text("SELECT id FROM artifact_materialization_attempts")).scalars()
        )


def test_stored_attempts_survive_and_a_second_unreleased_attempt_is_refused(guarded_database):
    target = prepared_target(guarded_database, "artifact_attempt", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        request_id = _seed_request(engine)
        stored = {
            _insert_attempt(engine, request_id, 1, released=True),
            _insert_attempt(engine, request_id, 2),
        }

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr
        assert _attempt_ids(engine) == stored
        assert _refused(
            engine, _attempt().text, {"id": uuid4(), "request_id": request_id, "number": 3}
        ) == ("23505", "uq_artifact_attempts_unreleased")

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        stored.add(_insert_attempt(engine, request_id, 3))
        assert _attempt_ids(engine) == stored
    finally:
        engine.dispose()


_REFUSED_UPDATES = {
    "cancel_overwritten": (
        {"cancelled": True},
        "cancel_requested_at = cancel_requested_at + interval '1 second'",
    ),
    "cancel_cleared": ({"cancelled": True}, "cancel_requested_at = NULL"),
    "lease_moved_back": ({}, "lease_expires_at = lease_expires_at - interval '1 second'"),
    "heartbeat_moved_back": ({}, "heartbeat_at = heartbeat_at - interval '1 second'"),
    "lease_renewed_after_finish": (
        {"finished": True},
        "lease_expires_at = lease_expires_at + interval '1 minute'",
    ),
    "heartbeat_after_finish": ({"finished": True}, "heartbeat_at = clock_timestamp()"),
    "child_recorded_after_finish": (
        {"finished": True},
        "child_pid = 4244, child_start_ticks = 8",
    ),
    "backend_registered_after_finish": (
        {"finished": True},
        "backend_pid = 4245, backend_start = now(), backend_application_name = 'late'",
    ),
}


@pytest.mark.parametrize("state, assignment", _REFUSED_UPDATES.values(), ids=_REFUSED_UPDATES)
def test_the_database_refuses_an_attempt_write_the_response_guard_refuses(
    migrated_engine, state, assignment
):
    request_id = _seed_request(migrated_engine)
    attempt_id = _insert_attempt(migrated_engine, request_id, 1, **state)

    refused = _refused(
        migrated_engine,
        f"UPDATE artifact_materialization_attempts SET {assignment} WHERE id = :id",
        {"id": attempt_id},
    )

    assert refused[0] == "23514"


def test_the_worker_writes_the_guard_admits_still_succeed(migrated_engine):
    request_id = _seed_request(migrated_engine)
    live = _insert_attempt(migrated_engine, request_id, 1)
    with migrated_engine.begin() as connection:
        for assignment in (
            (
                "heartbeat_at = clock_timestamp(), "
                "lease_expires_at = clock_timestamp() + interval '10 minutes'"
            ),
            "child_pid = 4244, child_start_ticks = 8",
            "backend_pid = 4245, backend_start = now(), backend_application_name = 'science'",
            "cancel_requested_at = now()",
            "finished_at = now(), terminal_reason = 'cancelled'",
            "backend_pid = NULL, backend_start = NULL, backend_application_name = NULL",
            "exit_confirmed_at = now(), released_at = now()",
        ):
            connection.execute(
                text(f"UPDATE artifact_materialization_attempts SET {assignment} WHERE id = :id"),
                {"id": live},
            )
    replacement = _insert_attempt(migrated_engine, request_id, 2)

    assert _attempt_ids(migrated_engine) == {live, replacement}
