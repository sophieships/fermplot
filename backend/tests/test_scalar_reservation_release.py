"""A failed scalar attempt returns its unwritten reserve and keeps its charged blobs."""

import json
import os
import sys
import time
from datetime import timedelta
from threading import Event

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import retained_reconcile as reconcile_cli
from app.models.domain import (
    RetainedStorageCapacity,
    ScientificBlob,
    ScientificStorageBudget,
    ScientificStorageReservation,
)
from app.services import retained_input_files
from app.services.retained_scalar_reconcile import reconcile_scalar_reservations
from app.services.retained_storage import RetainedStorageError
from app.workers import response_child
from tests.response_fixtures import _claim
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit, _execute
from tests.test_response_history import history_fixture as history_fixture


def _ledger(fixture):
    with Session(fixture.engine) as db:
        budget = db.scalar(select(ScientificStorageBudget))
        return (
            db.get(RetainedStorageCapacity, 1).reserved_bytes,
            budget.reserved_bytes,
            budget.accounted_bytes,
        )


def _reservation(fixture, claimed):
    with Session(fixture.engine) as db:
        reservation = db.scalar(select(ScientificStorageReservation).where(
            ScientificStorageReservation.attempt_id == claimed.attempt_id,
        ))
        charged = db.scalar(select(func.coalesce(func.sum(ScientificBlob.byte_length), 0)).where(
            ScientificBlob.creating_reservation_id == reservation.id,
        ))
        return reservation.id, reservation.state, int(charged)


def _fail_publication(monkeypatch):
    def refuse(*args, **kwargs):
        raise RetainedStorageError("retained_snapshot_timeout")

    monkeypatch.setattr(response_child, "begin_retained_publication", refuse)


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

    outcome, claimed = _execute(fixture)

    assert outcome["code"] == "storage_refused"
    _, state, charged = _reservation(fixture, claimed)
    assert charged > 0
    assert state == "abandoned"
    assert _ledger(fixture) == (reserved, budget_reserved, accounted + charged)


@pytest.mark.integration
def test_a_failure_whose_chunks_all_dedupe_returns_the_full_reserve(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    _admit(fixture)
    assert _execute(fixture)[0]["outcome"] == "published"
    before = _ledger(fixture)
    _fail_publication(monkeypatch)
    _admit(fixture, manual=True)

    outcome, claimed = _execute(fixture)

    assert outcome["code"] == "storage_refused"
    assert _reservation(fixture, claimed)[1:] == ("abandoned", 0)
    assert _ledger(fixture) == before


def _reconcile_cli(fixture, monkeypatch, capsys, *args):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", fixture.database_url)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(fixture.root))
    monkeypatch.setattr(sys, "argv", ["retained_reconcile", *args])
    monkeypatch.setattr(
        reconcile_cli, "reconcile_scalar_reservations",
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
    _fail_publication(monkeypatch)
    monkeypatch.setattr(response_child, "abandon_scientific_reservation", lambda *a, **k: None)
    _admit(fixture)
    _, claimed = _execute(fixture)
    reservation_id, _, charged = _reservation(fixture, claimed)
    committed = _blob_files(fixture)
    workspace = fixture.root / ".scientific-inputs" / str(fixture.actor.active_workspace.id)
    (workspace / "ff").mkdir()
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
    assert _reservation(fixture, claimed)[1] == "abandoned"
    assert _ledger(fixture) == (reserved, budget_reserved, accounted + charged)
    assert not any(path.exists() for path in leftovers)
    assert all(path.exists() for path in committed)
    assert _reconcile_cli(fixture, monkeypatch, capsys, "--apply") == []


@pytest.mark.integration
def test_the_reconciler_keeps_the_charge_of_an_attempt_that_was_never_released(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    _fail_publication(monkeypatch)
    monkeypatch.setattr(response_child, "abandon_scientific_reservation", lambda *a, **k: None)
    _admit(fixture)
    with Session(fixture.engine) as db:
        claimed = _claim(db)
    response_child.run_attempt(
        claimed, database_url=fixture.database_url, storage_root=fixture.root,
        max_retained_bytes=8 * 1024**2, stop=Event(),
    )
    leaked = _ledger(fixture)

    results = reconcile_scalar_reservations(
        fixture.engine, storage_root=fixture.root, older_than=timedelta(0), apply=True
    )

    assert [(result.outcome, result.reason) for result in results] == [
        ("needs_operator", "attempt_unreleased")
    ]
    assert _ledger(fixture) == leaked


@pytest.mark.integration
def test_an_interrupted_install_stays_charged_until_the_reconciler_removes_its_file(
    history_fixture, monkeypatch
):
    fixture = history_fixture
    before = _ledger(fixture)
    install = retained_input_files.install_retained_chunk
    interrupted = []

    def install_then_crash(storage_root, workspace_id, payload, *, checkpoint):
        proof = install(storage_root, workspace_id, payload, checkpoint=checkpoint)
        interrupted.append(storage_root / proof.storage_key)
        raise OSError("ledger commit lost")

    monkeypatch.setattr(retained_input_files, "install_retained_chunk", install_then_crash)
    _admit(fixture)
    outcome, claimed = _execute(fixture)
    assert outcome["code"] == "internal_error"
    assert _reservation(fixture, claimed)[1:] == ("active", 0)
    assert _ledger(fixture) != before
    later = interrupted[0].parent / (interrupted[0].parent.name + "0" * 62)
    later.write_bytes(b"another attempt's install")
    os.utime(later, (time.time() + 3600,) * 2)

    results = reconcile_scalar_reservations(
        fixture.engine, storage_root=fixture.root, older_than=timedelta(0), apply=True
    )

    assert [(result.outcome, result.removed_paths) for result in results] == [
        ("abandoned", (str(interrupted[0].relative_to(fixture.root)),))
    ]
    assert not interrupted[0].exists()
    assert later.exists()
    assert _ledger(fixture) == before
