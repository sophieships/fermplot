"""Preparation slots held by preview jobs through completion, expiration, and reaping."""

import pytest
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import utc_now
from app.models.domain import PreviewJob
from app.services.scientific_admission import (
    PREPARATION_CONCURRENT_LIMITS,
    AdmissionRefused,
    admit_preparation,
)
from app.workers.job_loop import JobReaper
from tests.preview_fixtures import (
    _CLAIM_TIMES,
    HOUR,
    _admissions,
    _admit,
    _claim_with_backend,
    _consume,
    _fail,
    _post,
    _rows,
    claim_preview,
    preview_job,
)
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.preview_fixtures import (
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import responses as responses


def _admit_then_rollback(fixture):
    with Session(fixture.engine) as db:
        admit_preparation(
            db,
            workspace_id=fixture.actor.active_workspace.id,
            principal_id=fixture.actor.id,
            ttl_seconds=FAMILY_POLICIES["preview"].wall_deadline_seconds,
        )
        db.rollback()


@pytest.mark.integration
def test_an_unclaimed_preview_never_locks_a_principal_out_of_preparations(
    previewable, unanswered_budget
):
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _post(previewable).status_code == 503
    assert _rows(previewable.engine, PreviewJob) == 2
    _admit_then_rollback(previewable)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("state", "holds"), [("queued", False), ("running", False), ("backend", True)]
)
def test_past_its_deadline_only_a_registered_backend_holds_a_slot_until_the_reaper_frees_it(
    previewable, backdate_row, state, holds
):
    engine = previewable.engine
    limit = PREPARATION_CONCURRENT_LIMITS["principal"]
    _admit(previewable, limit, age=HOUR)
    claims = {
        "queued": list,
        "running": lambda: [claim_preview(engine) for _ in range(limit)],
        "backend": lambda: _claim_with_backend(engine),
    }[state]()
    if holds:
        with pytest.raises(AdmissionRefused) as refusal:
            _admit_then_rollback(previewable)
        assert refusal.value.code == "preparation_concurrency_exceeded"
    else:
        _admit_then_rollback(previewable)
    for claim in claims:
        backdate_row("jobs", claim.job_id, HOUR, *_CLAIM_TIMES)
    JobReaper(engine, []).run_once()
    _admit_then_rollback(previewable)
    assert [preview_job(engine, claim.job_id).state for claim in claims] == ["failed"] * len(claims)


@pytest.mark.integration
def test_an_ended_preview_gives_its_preparation_slot_back_before_the_ttl(previewable, tmp_path):
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    with pytest.raises(AdmissionRefused) as refusal:
        _admit_then_rollback(previewable)
    assert refusal.value.code == "preparation_concurrency_exceeded"
    for _ in range(PREPARATION_CONCURRENT_LIMITS["principal"]):
        assert _consume(previewable, tmp_path).state == "succeeded"
    admissions = _admissions(previewable.engine)
    assert len(admissions) == 2
    assert all(admission.finished_at is not None for admission in admissions)
    assert all(admission.expires_at > utc_now() for admission in admissions)
    _admit(previewable)
    assert _rows(previewable.engine, PreviewJob) == 3


@pytest.mark.integration
def test_a_preview_whose_backend_is_unconfirmed_keeps_its_preparation_slot(previewable):
    engine = previewable.engine
    _admit(previewable, PREPARATION_CONCURRENT_LIMITS["principal"])
    for claim in _claim_with_backend(engine):
        assert _fail(engine, claim, backend_confirmed=False) == "failed"
    assert [admission.finished_at for admission in _admissions(engine)] == [None, None]
    with pytest.raises(AdmissionRefused) as refusal:
        _admit_then_rollback(previewable)
    assert refusal.value.code == "preparation_concurrency_exceeded"
