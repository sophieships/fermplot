"""Interval ends and attempt releases are stamped on the database clock, not the host's."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import (
    ExperimentReferenceRun,
    ExperimentUnitBinding,
    ScreeningImportAttempt,
    ScreeningImportBatch,
)
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _execution_rows,
    _move_request,
    _unassign_command,
    planning as planning,
)
from tests.response_fixtures import (
    APPLICATION_CLOCK_SKEW,
    database_clock,
    skewed_application_clock,
)
from tests.screening_fixtures import _commit, _publish, single_well_preview
from tests.screening_fixtures import screening as screening

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _bound(client, engine, parent):
    run = _execution_rows(engine)[0]
    bound = _binding_command(
        client, parent, {"bindings": [{"run_id": run, "unit": {"sample_role": "control"}}]}
    )
    assert bound.status_code == 200, bound.text
    return run


def _lagging(monkeypatch, engine):
    skewed_application_clock(monkeypatch, skew=-APPLICATION_CLOCK_SKEW)
    return database_clock(engine)


def _closed_interval(engine, run):
    with Session(engine) as db:
        return db.query(ExperimentUnitBinding).filter_by(run_id=run).filter(
            ExperimentUnitBinding.unbound_at.is_not(None)
        ).one()


def test_an_unassign_on_a_lagging_host_closes_the_interval_on_the_database_clock(
    planning, monkeypatch
):
    client, engine, _ = planning
    parent = _create(client).json()["result"]["id"]
    run = _bound(client, engine, parent)
    before = _lagging(monkeypatch, engine)

    assert _unassign_command(client, parent, run).status_code == 200

    closed = _closed_interval(engine, run)
    assert closed.bound_at <= before <= closed.unbound_at <= database_clock(engine)


def test_a_move_on_a_lagging_host_stamps_both_intervals_and_the_reference_on_the_database_clock(
    planning, monkeypatch
):
    client, engine, _ = planning
    source, destination = (_create(client, key=str(uuid4())).json()["result"]["id"] for _ in "ab")
    run = _bound(client, engine, source)
    reference = client.post(
        f"/api/experiments/{destination}/reference-runs",
        json={"run_id": run, "label": "Comparator", "position": 1},
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": client.get(f"/api/experiments/{destination}").headers["ETag"],
        },
    )
    assert reference.status_code == 200, reference.text
    before = _lagging(monkeypatch, engine)

    moved, _ = _move_request(client, [{
        "run_id": run, "expected_home_experiment_id": source, "experiment_id": destination,
        "unit": {"sample_role": "blank"}, "acknowledge_reference_removal": True,
    }])

    assert moved.status_code == 200, moved.text
    after = database_clock(engine)
    closed = _closed_interval(engine, run)
    with Session(engine) as db:
        opened = db.query(ExperimentUnitBinding).filter_by(run_id=run, unbound_at=None).one()
        removed = db.query(ExperimentReferenceRun).one()
    assert before <= closed.unbound_at == opened.bound_at == removed.removed_at <= after
    assert removed.added_at <= removed.removed_at


def test_a_reference_removed_on_a_lagging_host_is_stamped_on_the_database_clock(
    planning, monkeypatch
):
    client, engine, _ = planning
    parent = _create(client).json()["result"]["id"]
    run = _execution_rows(engine, statuses=("archived",))[0]
    path = f"/api/experiments/{parent}/reference-runs"

    def etag():
        return {"Idempotency-Key": str(uuid4()),
                "If-Match": client.get(f"/api/experiments/{parent}").headers["ETag"]}

    added = client.post(path, json={"run_id": run, "label": "Benchmark", "position": 1},
                        headers=etag())
    assert added.status_code == 200, added.text
    before = _lagging(monkeypatch, engine)

    assert client.post(f"{path}/{run}/remove", headers=etag()).status_code == 200

    with Session(engine) as db:
        removed = db.query(ExperimentReferenceRun).one()
    assert removed.added_at <= before <= removed.removed_at <= database_clock(engine)


def test_a_publication_on_a_lagging_host_releases_its_attempt_on_the_database_clock(
    screening, monkeypatch
):
    client, engine, _ = screening
    body = single_well_preview(screening)
    assert _commit(client, body).status_code == 202
    before = _lagging(monkeypatch, engine)

    assert _publish(engine).state == "published"

    with Session(engine) as db:
        batch = db.get_one(ScreeningImportBatch, UUID(body["batch_id"]))
        attempt = db.query(ScreeningImportAttempt).filter_by(batch_id=batch.id).one()
    assert before <= attempt.claimed_at <= attempt.released_at <= database_clock(engine)
    assert attempt.released_at == batch.published_at
