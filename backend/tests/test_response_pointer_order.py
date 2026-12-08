"""Database ordering of response result pointers across catalogue plans."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.migration_fixtures import postgres_error
from tests.response_fixtures import (
    _activate_plan,
    _recompute,
    claim_response,
    publish_under_second_plan,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration

_REPOINT = text(
    """
    UPDATE public.experiment_response_results AS pointer
       SET job_id = subject.id, plan_registration_id = subject.plan_registration_id,
           plan_digest = subject.plan_digest
      FROM public.response_jobs AS subject
     WHERE subject.id = :job AND pointer.run_id = subject.run_id
    """
)


def _refusal(engine, job) -> str | None:
    """Move the cell's pointer to ``job`` under its own plan, roll back, and return the refusal."""
    with engine.connect() as connection:
        try:
            connection.execute(_REPOINT, {"job": job})
        except IntegrityError as refused:
            return postgres_error(refused).diag.message_primary
        finally:
            connection.rollback()
    return None


def _cancel(study, job_id) -> None:
    current = study.client.get(f"/api/response-jobs/{job_id}")
    cancelled = study.client.post(
        f"/api/response-jobs/{job_id}/cancel",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": current.headers["ETag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def test_an_earlier_admission_takes_the_pointer_only_while_it_runs_under_the_active_plan(
    retained_study, migrated_engine
):
    study = retained_study
    cancelled = study.job_id
    _cancel(study, cancelled)
    readmitted = _recompute(study.client, study.experiment_id, study.selection)
    assert readmitted.status_code == 202, readmitted.text
    running = claim_response(study.engine).job_id
    publish_under_second_plan(study)

    assert _refusal(migrated_engine, running) == (
        "response result pointer cannot move to an inactive plan"
    )
    _activate_plan(study.engine, study.catalogue, **study.plan)
    assert _refusal(migrated_engine, cancelled) == (
        "response result pointer cannot move to an older cancelled job"
    )
    assert _refusal(migrated_engine, running) is None
