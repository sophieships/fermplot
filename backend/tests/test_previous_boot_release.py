"""Releasing an earlier boot needs the host journal to list it, then finalises every family."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ResponseJobAttempt,
    ScientificPreviewAttempt,
)
from app.workers import response_control
from app.workers.artifact_control import claim_next_request
from app.workers.preview_control import claim_next_preview
from app.workers.process_identity import HostIdentity
from app.workers.stranded_release import BootNotProven, release_previous_boot
from tests.artifact_fixtures import _async_refresh, _created_artifact, _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.preview_fixtures import _admit, previewable as previewable
from tests.response_fixtures import (
    FakeJournal,
    _queued_jobs,
    claim_under,
    plain_boot_list,
    responses as responses,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

EARLIER = uuid4()
CURRENT = uuid4()
JOURNAL = FakeJournal(plain_boot_list(EARLIER, CURRENT))


def _released(engine, model):
    with Session(engine) as db:
        rows = db.execute(select(model.id, model.released_at.is_not(None), model.terminal_reason))
        return {attempt_id: (released, reason) for attempt_id, released, reason in rows}


@pytest.fixture
def stranded(responses, monkeypatch):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 3)
    earlier = claim_under(engine, HostIdentity(EARLIER, 4026532001, uuid4()))
    current = claim_under(engine, HostIdentity(CURRENT, 4026532001, uuid4()))
    stranger = claim_under(engine, HostIdentity(uuid4(), 4026532001, uuid4()))
    return engine, earlier.attempt_id, current.attempt_id, stranger.attempt_id


def test_a_listed_earlier_boot_releases_only_its_attempts_once(stranded):
    engine, earlier, current, stranger = stranded
    before = _released(engine, ResponseJobAttempt)

    result = release_previous_boot(
        engine, boot_id=EARLIER, current_boot_id=CURRENT, journal=JOURNAL
    )

    assert result == {
        "released": [{"family": "response", "attempt_id": str(earlier)}],
        "retained_backend_unconfirmed": [],
    }
    after = _released(engine, ResponseJobAttempt)
    assert after[earlier] == (True, "supervisor_lost")
    assert after[current] == before[current] and after[stranger] == before[stranger]
    again = release_previous_boot(engine, boot_id=EARLIER, current_boot_id=CURRENT, journal=JOURNAL)
    assert not any(again.values())
    assert _released(engine, ResponseJobAttempt) == after


@pytest.mark.parametrize("which", ["current", "unlisted"])
def test_the_current_or_an_unlisted_boot_is_refused_and_nothing_changes(stranded, which):
    engine, _earlier, current, stranger = stranded
    boot = CURRENT if which == "current" else uuid4()
    before = _released(engine, ResponseJobAttempt)

    with pytest.raises(BootNotProven) as refusal:
        release_previous_boot(engine, boot_id=boot, current_boot_id=CURRENT, journal=JOURNAL)

    assert refusal.value.boot_id == boot and str(boot) in str(refusal.value)
    assert _released(engine, ResponseJobAttempt) == before


def _claimed_preview(request):
    fixture = request.getfixturevalue("previewable")
    _admit(fixture)
    with Session(fixture.engine) as db:
        claim = claim_next_preview(
            db, host=HostIdentity(EARLIER, 4026532001, uuid4()),
            supervisor_pid=4242, supervisor_start_ticks=1,
        )
    return fixture.engine, ScientificPreviewAttempt, claim.preview_id, None


def _claimed_artifact(request):
    study = request.getfixturevalue("series_study")
    _async_refresh(study, _created_artifact(study, _timeseries_spec(study)))
    with Session(study.engine) as db:
        claim = claim_next_request(
            db, host=HostIdentity(EARLIER, 4026532001, uuid4()),
            supervisor_pid=4242, supervisor_start_ticks=1,
        )
    return study.engine, ArtifactMaterializationAttempt, claim.attempt_id, claim.request_id


@pytest.mark.parametrize("family,claimed", [("preview", _claimed_preview), ("artifact", _claimed_artifact)])
def test_preview_and_artifact_attempts_release_through_their_finalisers(request, family, claimed):
    engine, model, attempt_id, request_id = claimed(request)

    result = release_previous_boot(
        engine, boot_id=EARLIER, current_boot_id=CURRENT, journal=JOURNAL
    )

    assert result["released"] == [{"family": family, "attempt_id": str(attempt_id)}]
    assert _released(engine, model)[attempt_id] == (True, "supervisor_lost")
    if request_id is not None:
        with Session(engine) as db:
            assert db.get(ArtifactMaterializationRequest, request_id).state == "queued"
