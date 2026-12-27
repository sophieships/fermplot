"""A failed scalar job claim returns its unwritten reserve and keeps its charged blobs."""

import json
import os
import sys
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import retained_reconcile as reconcile_cli
from app.models.domain import (
    Job,
    RetainedStorageCapacity,
    ScientificBlob,
    ScientificStorageBudget,
    ScientificStorageReservation,
)
from app.services import retained_input_files
from app.services.retained_scalar_reconcile import reconcile_scalar_reservations
from app.services.retained_storage import RetainedStorageError, reserve_scientific_storage
from app.workers import job_backends, job_queue, response_control
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import claim_response, release_claim, run_claimed
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit, _execute
from tests.test_response_history import history_fixture as history_fixture


def _ledger(fixture):
    with Session(fixture.engine) as db:
        budget = db.scalar(select(ScientificStorageBudget))
        return (
            db.get_one(RetainedStorageCapacity, 1).reserved_bytes,
            budget.reserved_bytes,
            budget.accounted_bytes,
        )


def _reservation(fixture, claim):
    with Session(fixture.engine) as db:
        reservation = db.scalar(
            select(ScientificStorageReservation).where(
                ScientificStorageReservation.request_id == claim.job_id,
                ScientificStorageReservation.attempt_id == claim.token,
            )
        )
        charged = db.scalar(
            select(func.coalesce(func.sum(ScientificBlob.byte_length), 0)).where(
                ScientificBlob.creating_reservation_id == reservation.id,
            )
        )
        return reservation.id, reservation.state, int(charged)


def _fail_publication(monkeypatch):
    def refuse(*args, **kwargs):
        raise RetainedStorageError("retained_snapshot_timeout")

    monkeypatch.setattr(response_control, "begin_retained_publication", refuse)


def _blob_files(fixture):
    return sorted((fixture.root / ".scientific-inputs").rglob("*"))


@pytest.mark.integration
def test_a_failure_after_a_new_chunk_returns_only_the_unwritten_reserve(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    reserved, budget_reserved, accounted = _ledger(fixture)
    _fail_publication(monkeypatch)
    _admit(fixture)

    refused, claim = _execute(fixture)

    assert refused.code == "storage_refused"
    _, state, charged = _reservation(fixture, claim)
    assert charged > 0
    assert state == "abandoned"
    assert _ledger(fixture) == (reserved, budget_reserved, accounted + charged)


@pytest.mark.integration
def test_a_failure_whose_chunks_all_dedupe_returns_the_full_reserve(history_fixture, monkeypatch):
    fixture = history_fixture
    _admit(fixture)
    assert _execute(fixture)[0] is None
    before = _ledger(fixture)
    _fail_publication(monkeypatch)
    _admit(fixture, manual=True)

    refused, claim = _execute(fixture)

    assert refused.code == "storage_refused"
    assert _reservation(fixture, claim)[1:] == ("abandoned", 0)
    assert _ledger(fixture) == before


def _reconcile_now(fixture, older_than=timedelta(0)):
    return reconcile_scalar_reservations(
        fixture.engine, storage_root=fixture.root, older_than=older_than, apply=True
    )


def _leak_reservation(monkeypatch):
    _fail_publication(monkeypatch)
    monkeypatch.setattr(response_control, "abandon_scientific_reservation", lambda *a, **k: None)


def _reconcile_cli(fixture, monkeypatch, capsys, *args):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", fixture.database_url)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(fixture.root))
    monkeypatch.setattr(sys, "argv", ["retained_reconcile", *args])
    monkeypatch.setattr(
        reconcile_cli,
        "reconcile_scalar_reservations",
        lambda bind, **kwargs: reconcile_scalar_reservations(
            bind, **{**kwargs, "older_than": timedelta(0)}
        ),
    )
    assert reconcile_cli.main() == 0
    report = json.loads(capsys.readouterr().out)
    return [entry for entry in report["reservations"] if entry["purpose"] == "scalar"]


@pytest.mark.integration
def test_the_reconciler_releases_a_leaked_scalar_reservation_and_its_row_less_chunks(
    history_fixture, monkeypatch, capsys
):
    fixture = history_fixture
    reserved, budget_reserved, accounted = _ledger(fixture)
    _leak_reservation(monkeypatch)
    _admit(fixture)
    _, claim = _execute(fixture)
    reservation_id, _, charged = _reservation(fixture, claim)
    committed = _blob_files(fixture)
    workspace = fixture.root / ".scientific-inputs" / str(fixture.actor.active_workspace.id)
    (workspace / "ff").mkdir(exist_ok=True)
    leftovers = (workspace / "ff" / ("f" * 64), workspace / "ff" / ".pending-interrupted")
    for path in leftovers:
        path.write_bytes(b"interrupted install")
        os.utime(path, (0, 0))
    leaked = _ledger(fixture)
    assert leaked[0] > reserved

    report = _reconcile_cli(fixture, monkeypatch, capsys)

    assert [(entry["reservation_id"], entry["outcome"]) for entry in report] == [
        (str(reservation_id), "abandoned")
    ]
    assert sorted(report[0]["removed_paths"]) == sorted(
        str(path.relative_to(fixture.root)) for path in leftovers
    )
    assert _ledger(fixture) == leaked
    assert all(path.exists() for path in leftovers)

    applied = _reconcile_cli(fixture, monkeypatch, capsys, "--apply")

    assert [entry["outcome"] for entry in applied] == ["abandoned"]
    assert _reservation(fixture, claim)[1] == "abandoned"
    assert _ledger(fixture) == (reserved, budget_reserved, accounted + charged)
    assert not any(path.exists() for path in leftovers)
    assert all(path.exists() for path in committed)
    assert _reconcile_cli(fixture, monkeypatch, capsys, "--apply") == []


def _reasons(results):
    return [(result.outcome, result.reason) for result in results]


@pytest.mark.integration
def test_the_reconciler_keeps_the_charge_of_a_claim_that_was_never_released(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    _leak_reservation(monkeypatch)
    _admit(fixture)
    claim = claim_response(fixture.engine)
    run_claimed(claim, database_url=fixture.database_url, storage_root=fixture.root)
    leaked = _ledger(fixture)

    results = _reconcile_now(fixture)

    assert _reasons(results) == [("needs_operator", "attempt_unreleased")]
    assert _ledger(fixture) == leaked


def _reserve(fixture, claim):
    return reserve_scientific_storage(
        fixture.engine,
        fixture.actor,
        request_id=claim.job_id,
        attempt_id=claim.token,
        max_bytes=8192,
        storage_root=fixture.root,
    )


@pytest.mark.integration
def test_reaped_claim_cannot_charge_the_successors_allowance(history_fixture, backdate_attempt):
    fixture = history_fixture
    _admit(fixture)
    stale = claim_response(fixture.engine)
    backdate_attempt(Job, stale.job_id, timedelta(minutes=5))
    assert job_queue.transact(fixture.engine, job_queue.reap) == 1
    successor = claim_response(fixture.engine)
    assert successor.job_id == stale.job_id
    before = _ledger(fixture)
    with pytest.raises(RetainedStorageError, match="lease_lost"):
        _reserve(fixture, stale)
    assert _ledger(fixture) == before
    _reserve(fixture, successor)
    assert _reservation(fixture, successor)[1:] == ("active", 0)


@pytest.mark.integration
def test_terminal_job_with_unconfirmed_backend_keeps_its_charge(history_fixture):
    fixture = history_fixture
    _admit(fixture)
    claim = claim_response(fixture.engine)
    _reserve(fixture, claim)
    with fixture.engine.connect() as backend:
        assert job_queue.transact(
            fixture.engine,
            lambda db: job_backends.register_backend(db, claim, backend, "fermplot-response:test"),
        )
        assert (
            release_claim(fixture.engine, claim, "internal_error", backend_confirmed=False)
            == "failed"
        )
        charged = _ledger(fixture)
        assert _reasons(_reconcile_now(fixture)) == [("needs_operator", "backend_unconfirmed")]
        assert _ledger(fixture) == charged


@pytest.mark.integration
def test_reconciliation_passes_a_full_page_of_missing_jobs_with_tied_timestamps(history_fixture):
    fixture = history_fixture
    _admit(fixture)
    claim = claim_response(fixture.engine)
    orphan = _reserve(fixture, claim)
    assert release_claim(fixture.engine, claim, "internal_error") == "failed"
    with Session(fixture.engine) as db, db.begin():
        created = db.get_one(ScientificStorageReservation, orphan).created_at
        db.add_all(
            ScientificStorageReservation(
                id=UUID(int=index),
                workspace_id=claim.workspace_id,
                request_id=uuid4(),
                attempt_id=uuid4(),
                purpose="scalar",
                byte_ceiling=1,
                remaining_bytes=1,
                created_at=created,
            )
            for index in range(1000)
        )
        db.get_one(RetainedStorageCapacity, 1).reserved_bytes += 1000
        db.get_one(ScientificStorageBudget, claim.workspace_id).reserved_bytes += 1000

    charged = _ledger(fixture)
    results = _reconcile_now(fixture)
    assert _reasons(results[:-1]) == [("needs_operator", "attempt_missing")] * 1000
    assert (results[-1].reservation_id, results[-1].outcome) == (orphan, "abandoned")
    assert _ledger(fixture) == (charged[0] - 8192, charged[1] - 8192, charged[2])


@pytest.mark.integration
@pytest.mark.parametrize(
    ("code", "state"),
    [("storage_refused", "failed"), ("worker_stopped", "queued")],
    ids=["finished", "requeued"],
)
def test_the_reconciler_keeps_the_charge_of_a_claim_released_within_its_age(
    history_fixture, monkeypatch, backdate_row, code, state
):
    fixture = history_fixture
    _leak_reservation(monkeypatch)
    _admit(fixture)
    claim = claim_response(fixture.engine)
    run_claimed(claim, database_url=fixture.database_url, storage_root=fixture.root)
    assert release_claim(fixture.engine, claim, code) == state
    reservation_id = _reservation(fixture, claim)[0]
    backdate_row(
        ScientificStorageReservation.__tablename__,
        reservation_id,
        timedelta(hours=2),
        "created_at",
    )
    leaked = _ledger(fixture)

    results = _reconcile_now(fixture, older_than=timedelta(hours=1))

    assert _reasons(results) == [("needs_operator", "attempt_recently_released")]
    assert _ledger(fixture) == leaked


_install = retained_input_files.install_retained_chunk


def interrupt_install(fixture, monkeypatch):
    """Run a job whose chunk file installs but whose blob row never commits."""
    interrupted = []

    def install_then_crash(storage_root, workspace_id, payload, *, checkpoint):
        proof = _install(storage_root, workspace_id, payload, checkpoint=checkpoint)
        interrupted.append(storage_root / proof.storage_key)
        raise OSError("ledger commit lost")

    monkeypatch.setattr(retained_input_files, "install_retained_chunk", install_then_crash)
    refused, claim = _execute(fixture)
    assert refused.code == "internal_error"
    assert _reservation(fixture, claim)[1:] == ("active", 0)
    return interrupted[0]


@pytest.mark.integration
def test_an_interrupted_install_stays_charged_until_the_reconciler_removes_its_file(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    before = _ledger(fixture)
    _admit(fixture)
    interrupted = interrupt_install(fixture, monkeypatch)
    assert _ledger(fixture) != before

    results = _reconcile_now(fixture)

    assert [(result.outcome, result.removed_paths) for result in results] == [
        ("abandoned", (str(interrupted.relative_to(fixture.root)),))
    ]
    assert not interrupted.exists()
    assert _ledger(fixture) == before
