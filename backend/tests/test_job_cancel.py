"""Cancellation preconditions and no-op behavior on the shared job command."""

from datetime import UTC, datetime
from functools import partial
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal
from app.models.domain import Job, TargetType
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.jobs import cancel_job

pytestmark = pytest.mark.core


@pytest.mark.parametrize(
    ("state", "revision", "status"),
    [
        ("succeeded", None, 428),
        ("succeeded", 1, 412),
        ("succeeded", 2, 200),
        ("failed", 2, 200),
        ("cancelled", 2, 200),
        ("running", 2, 200),
    ],
)
def test_cancel_checks_the_revision_before_leaving_the_job_unchanged(
    state, revision, status, principal_factory
):
    actor = principal_factory("scientist")
    stamp = datetime(2026, 12, 8, tzinfo=UTC)
    job_id = uuid4()
    expected_etag = f'"response_job:{job_id}:2"'
    cancel_requested_at = stamp if state in {"running", "cancelled"} else None
    finished_at = None if state == "running" else stamp
    job = Job(
        id=job_id,
        workspace_id=actor.active_workspace.id,
        state=state,
        control_revision=2,
        cancel_requested_at=cancel_requested_at,
        finished_at=finished_at,
    )
    db = Mock(spec=Session)
    db.execute.return_value.scalar_one_or_none.return_value = job
    context = CommandContext(
        receipt_id=uuid4(),
        workspace_id=actor.active_workspace.id,
        actor=actor,
        audit=AuditContext.test(actor),
        request=CommandRequest(
            operation="response_job.cancel",
            idempotency_key=None,
            path={"job_id": str(job_id)},
            body={},
            precondition=None if revision is None else f'"response_job:{job_id}:{revision}"',
        ),
    )
    cancel = partial(
        cancel_job,
        db,
        context,
        job_id,
        target_type=TargetType.RESPONSE_JOB,
        revision=lambda row: row.control_revision,
    )

    if status == 200:
        result = cancel()
        assert (result.status_code, result.result_id, result.record_revision) == (200, job_id, 2)
    else:
        with pytest.raises(Refusal) as refused:
            cancel()
        assert refused.value.status == status
        if revision is None:
            assert refused.value.detail == {"code": "precondition_required"}
        else:
            assert refused.value.detail == {
                "code": "precondition_failed",
                "current_record_revision": "2",
                "etag": expected_etag,
            }

    assert (job.state, job.control_revision, job.cancel_requested_at, job.finished_at) == (
        state,
        2,
        cancel_requested_at,
        finished_at,
    )
    db.flush.assert_not_called()
