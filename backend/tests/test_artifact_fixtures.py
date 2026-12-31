"""The artifact study fixtures publish every response job the way the worker does."""

from time import monotonic

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import transaction_budget
from app.models.domain import AuditLog, Job
from app.services import retained_input_files
from app.workers.response_control import RESPONSE_KIND
from tests.artifact_fixtures import author_response, compute_responses
from tests.artifact_fixtures import series_study as series_study

pytestmark = [pytest.mark.integration, pytest.mark.cold_start]


def test_a_job_whose_chunk_install_outlasted_the_storage_budget_publishes_on_its_next_claim(
    series_study, tmp_path, monkeypatch
):
    study = author_response(series_study, tmp_path)
    install, stalled_seconds = retained_input_files.install_retained_chunk, []

    def install_after_a_stall(*arguments, **keywords):
        if not stalled_seconds:
            stalled_seconds.append(6.0)
        return install(*arguments, **keywords)

    monkeypatch.setattr(retained_input_files, "install_retained_chunk", install_after_a_stall)
    monkeypatch.setattr(transaction_budget, "monotonic", lambda: monotonic() + sum(stalled_seconds))

    compute_responses(study, tmp_path, study.run_ids)

    with Session(study.engine) as db:
        jobs = db.execute(
            select(Job.id, Job.state, Job.attempt_count)
            .where(Job.kind == RESPONSE_KIND.name)
            .order_by(Job.enqueue_order)
        ).all()
        first_job_moves = db.execute(
            select(
                AuditLog.after_json["state"].astext,
                AuditLog.after_json["attempt_outcome"].astext,
            )
            .where(AuditLog.actor == "job-worker", AuditLog.target_id == str(jobs[0].id))
            .order_by(AuditLog.id)
        ).all()
    assert [(job.state, job.attempt_count) for job in jobs] == [
        ("succeeded", 2),
        ("succeeded", 1),
    ]
    assert [tuple(move) for move in first_job_moves] == [("queued", "busy_contention")]
