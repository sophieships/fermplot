"""Measured retained capacity: exact-byte documents, headroom arithmetic and apply gating."""

import json
import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import retained_reconcile as reconcile_cli, retained_storage as cli
from app.models.domain import (
    AuditAction,
    RetainedStorageCapacity,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
    Workspace,
)
from app.schemas.retained_storage_configuration import (
    BudgetRecord,
    CapacityRecord,
    DatabaseIdentity,
    LedgerTotals,
    ReservationTotals,
    RetainedStorageMeasurement,
    RetainedStoragePlan,
    VolumeMeasurement,
)
from app.services import retained_storage as storage, retained_storage_operations as operations
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.retained_storage import RetainedStorageError
from app.services.retained_storage_operations import (
    AccountingState,
    decide,
    document_digest,
    evaluate_plan,
    measure_volume,
    plan_template,
    unledgered_chunk_bytes,
)

from tests.retained_graph_fixtures import retained_graph as retained_graph


WORKSPACE = UUID("00000000-0000-4000-8000-00000000000a")
DIGEST = "a" * 64
FAR = monotonic() + 3600


def _totals(**overrides):
    values = dict(
        reservation_count=0,
        remaining_bytes=0,
        scalar_remaining_bytes=0,
        active_count=0,
        active_remaining_bytes=0,
        upload_active_remaining_bytes=0,
        scalar_active_remaining_bytes=0,
        published_count=0,
        abandoned_count=0,
    )
    values.update(overrides)
    return ReservationTotals(**values)


def _ledger(**overrides):
    values = dict(
        blob_count=0,
        blob_bytes=0,
        manifest_count=0,
        chunk_count=0,
        source_pin_count=0,
        upload_count=0,
        upload_bytes=0,
    )
    values.update(overrides)
    return LedgerTotals(**values)


def _measurement(tmp_path, *, capacity=None, budget=None, available=1_000_000, reserve=0):
    return RetainedStorageMeasurement(
        schema_version=1,
        workspace_id=WORKSPACE,
        volume=VolumeMeasurement(
            platform="synthetic test platform",
            kernel="synthetic",
            root=str(tmp_path),
            device=tmp_path.stat().st_dev,
            filesystem_bytes=2_000_000,
            available_bytes=available,
            measured_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
            duration_ms=3,
        ),
        database=DatabaseIdentity(
            database="fermplot_test_fs",
            server_version_num=160000,
            size_bytes=12345,
            schema_revision="retained_inputs_20260905_01",
        ),
        capacity=capacity,
        budget=budget,
        budget_count=0 if budget is None else 1,
        volume_reservations=_totals(reservation_count=1 if reserve else 0, remaining_bytes=reserve),
        workspace_reservations=_totals(),
        volume_ledger=_ledger(),
        workspace_ledger=_ledger(),
        other_budgets=(),
        unledgered_chunk_bytes=0,
    )


def _plan(tmp_path, *, floor=100_000, limit=200_000, measurement=None, **overrides):
    template = plan_template(measurement or _measurement(tmp_path))
    template.update(
        minimum_free_bytes=floor,
        retained_limit_bytes=limit,
        rationale="synthetic fixture allowance chosen from measured headroom",
    )
    template.update(overrides)
    return RetainedStoragePlan.model_validate_json(json.dumps(template))


def _state(**overrides):
    values = dict(
        capacity=None,
        budget=None,
        volume_remaining_bytes=0,
        workspace_blob_bytes=0,
        workspace_scalar_remaining_bytes=0,
        retained_evidence=False,
        workspace_evidence=False,
    )
    values.update(overrides)
    return AccountingState(**values)


def test_plan_template_becomes_a_plan_only_when_the_operator_fills_every_choice(tmp_path):
    measurement = _measurement(tmp_path)
    template = plan_template(measurement)

    assert template["measurement_digest"] == document_digest(measurement)
    assert (
        template["minimum_free_bytes"],
        template["retained_limit_bytes"],
        template["rationale"],
    ) == (None, None, None)
    with pytest.raises(ValidationError):
        RetainedStoragePlan.model_validate_json(json.dumps(template))
    plan = _plan(tmp_path)
    assert (plan.minimum_free_bytes, plan.retained_limit_bytes) == (100_000, 200_000)


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"retained_limit_bytes": 1.5}, id="fractional-bytes"),
        pytest.param({"retained_limit_bytes": "200000"}, id="string-bytes"),
        pytest.param({"retained_limit_bytes": 0}, id="zero-allowance"),
        pytest.param({"minimum_free_bytes": -1}, id="negative-floor"),
        pytest.param({"rationale": "   "}, id="blank-rationale"),
        pytest.param({"approved_by_scientist": True}, id="unknown-field"),
        pytest.param({"measurement_digest": "not-a-digest"}, id="bad-digest"),
    ],
)
def test_plan_documents_are_exact_integers_with_no_unknown_fields(tmp_path, overrides):
    with pytest.raises(ValidationError):
        _plan(tmp_path, **overrides)


def test_headroom_arithmetic_is_exact_bytes(tmp_path):
    arithmetic = evaluate_plan(
        _plan(tmp_path, floor=100_000, limit=250_000),
        available_bytes=1_000_000,
        total_remaining_reserve_bytes=300_000,
        workspace_accounted_bytes=40_000,
        workspace_remaining_bytes=10_000,
    )

    assert arithmetic.volume_available_for_new_reservations == 600_000
    assert arithmetic.workspace_committed_bytes == 50_000
    assert arithmetic.additional_allowance_bytes == 200_000


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        pytest.param(
            dict(available_bytes=350_000, total_remaining_reserve_bytes=300_000),
            "exceeds available",
            id="floor-plus-reserve-over-available",
        ),
        pytest.param(
            dict(workspace_accounted_bytes=200_000, workspace_remaining_bytes=1),
            "below the workspace's committed",
            id="allowance-below-committed",
        ),
        pytest.param(
            dict(available_bytes=150_000),
            "exceeds the volume's",
            id="additional-over-headroom",
        ),
    ],
)
def test_headroom_refusals_name_the_measured_limit(tmp_path, kwargs, message):
    arguments = dict(
        available_bytes=1_000_000,
        total_remaining_reserve_bytes=0,
        workspace_accounted_bytes=0,
        workspace_remaining_bytes=0,
    )
    arguments.update(kwargs)
    with pytest.raises(ValueError, match=message):
        evaluate_plan(_plan(tmp_path, floor=100_000, limit=200_000), **arguments)


def test_decide_distinguishes_reviewed_applied_and_foreign_states(tmp_path):
    plan = _plan(tmp_path)
    device = tmp_path.stat().st_dev

    assert decide(plan, _state(), device=device) == "apply"
    applied = _state(
        capacity=CapacityRecord(
            volume_device=device,
            minimum_free_bytes=100_000,
            reserved_bytes=0,
            measurement_digest=plan.measurement_digest,
        ),
        budget=BudgetRecord(
            retained_limit_bytes=200_000,
            accounted_bytes=0,
            reserved_bytes=0,
            measurement_digest=plan.measurement_digest,
        ),
        retained_evidence=True,
    )
    assert decide(plan, applied, device=device) == "already_applied"
    with pytest.raises(ValueError, match="fresh-target restore"):
        decide(plan, _state(), device=device + 1)
    with pytest.raises(ValueError, match="sums changed"):
        decide(plan, _state(volume_remaining_bytes=512), device=device)
    other_floor = _state(
        capacity=applied.capacity.model_copy(update={"minimum_free_bytes": 1}),
        budget=applied.budget,
        retained_evidence=True,
    )
    with pytest.raises(ValueError, match="differ from both"):
        decide(plan, other_floor, device=device)


def test_existing_capacity_bound_to_another_device_refuses_even_from_its_own_template(tmp_path):
    device = tmp_path.stat().st_dev
    bound_elsewhere = CapacityRecord(
        volume_device=device + 1, minimum_free_bytes=1, reserved_bytes=0, measurement_digest=DIGEST
    )
    plan = _plan(tmp_path, measurement=_measurement(tmp_path, capacity=bound_elsewhere))
    state = _state(capacity=bound_elsewhere, retained_evidence=True)
    assert (plan.device, plan.expected_capacity) == (device, bound_elsewhere)

    with pytest.raises(ValueError, match="bound to device"):
        decide(plan, state, device=device)


@pytest.mark.parametrize(
    ("state", "message"),
    [
        pytest.param(
            _state(retained_evidence=True), "without a capacity row", id="volume-evidence"
        ),
        pytest.param(
            _state(
                capacity=CapacityRecord(
                    volume_device=0,
                    minimum_free_bytes=1,
                    reserved_bytes=0,
                    measurement_digest=DIGEST,
                ),
                retained_evidence=True,
                workspace_evidence=True,
            ),
            "without a budget row",
            id="workspace-evidence",
        ),
    ],
)
def test_ordinary_first_configuration_refuses_to_adopt_existing_evidence(tmp_path, state, message):
    device = tmp_path.stat().st_dev
    if state.capacity is not None:
        state = _state(
            capacity=state.capacity.model_copy(update={"volume_device": device}),
            retained_evidence=True,
            workspace_evidence=True,
        )
        plan = _plan(tmp_path, measurement=_measurement(tmp_path, capacity=state.capacity))
    else:
        plan = _plan(tmp_path)

    with pytest.raises(ValueError, match=message):
        decide(plan, state, device=device)


def test_persisted_counters_must_equal_the_all_state_ledger_sums(tmp_path):
    device = tmp_path.stat().st_dev
    capacity = CapacityRecord(
        volume_device=device, minimum_free_bytes=1, reserved_bytes=0, measurement_digest=DIGEST
    )
    plan = _plan(
        tmp_path,
        measurement=_measurement(tmp_path, capacity=capacity, reserve=700),
    )

    with pytest.raises(ValueError, match="reserved_bytes differs"):
        decide(
            plan,
            _state(capacity=capacity, volume_remaining_bytes=700, retained_evidence=True),
            device=device,
        )


def test_measure_volume_reports_the_canonical_root_and_its_device(tmp_path):
    root = tmp_path / "retained"
    root.mkdir()

    volume = measure_volume(root)

    assert volume.root == str(root.resolve())
    assert volume.device == root.stat().st_dev
    assert 0 < volume.available_bytes <= volume.filesystem_bytes
    (tmp_path / "link").symlink_to(root, target_is_directory=True)
    with pytest.raises(RetainedStorageError, match="path_invalid"):
        measure_volume(tmp_path / "link")


def _chunk_tree(tmp_path):
    tree = tmp_path / ".scientific-inputs" / str(WORKSPACE) / "ab"
    tree.mkdir(parents=True)
    (tree / ("ab" + "c" * 62)).write_bytes(b"ledgered")
    (tree / ".pending-x").write_bytes(b"pending bytes")
    (tree / "link").symlink_to(tree / ".pending-x")
    db = MagicMock()
    db.execute.return_value.scalars.return_value = [
        f".scientific-inputs/{WORKSPACE}/ab/ab{'c' * 62}"
    ]
    return db


@pytest.mark.integration
def test_unledgered_chunk_bytes_counts_only_files_no_blob_claims_in_bounded_batches(retained_graph):
    db, rows = retained_graph
    root = rows["root"]
    tree = root / ".scientific-inputs" / str(rows["workspace"].id)
    for index in range(operations.MEMBERSHIP_BATCH):
        (tree / f".pending-{index}").write_bytes(b"orphan")
    (tree / "link").symlink_to(tree / ".pending-0")

    assert unledgered_chunk_bytes(db, root, deadline=FAR) == (
        operations.MEMBERSHIP_BATCH * len(b"orphan")
    )


def test_chunk_tree_walk_refuses_a_passed_deadline_and_an_oversized_tree(tmp_path, monkeypatch):
    db = _chunk_tree(tmp_path)

    with pytest.raises(RetainedStorageError, match="measurement_deadline"):
        unledgered_chunk_bytes(db, tmp_path, deadline=monotonic() - 1)
    monkeypatch.setattr(operations, "MAX_CHUNK_TREE_FILES", 1)
    with pytest.raises(RetainedStorageError, match="too_large"):
        unledgered_chunk_bytes(db, tmp_path, deadline=FAR)


def test_measurement_refuses_more_configured_budgets_than_it_can_report(tmp_path, monkeypatch):
    monkeypatch.setattr(operations, "MAX_OTHER_BUDGETS", 1)
    db = MagicMock()
    db.execute.return_value.scalar_one.return_value = 3

    with pytest.raises(RetainedStorageError, match="budget_count_too_large"):
        operations.measure(db, workspace_id=WORKSPACE, storage_root=tmp_path, deadline=FAR)


def test_measurement_directory_is_private_and_never_overwritten(tmp_path, monkeypatch):
    measurement = _measurement(tmp_path)
    monkeypatch.setattr(
        cli, "measure", lambda db, *, workspace_id, storage_root, deadline: measurement
    )
    output = tmp_path / "evidence" / "measurement-1"

    report = cli.write_measurement(
        MagicMock(), workspace_id=WORKSPACE, storage_root=tmp_path, output=output, deadline=FAR
    )

    assert report["measurement_digest"] == document_digest(measurement)
    assert stat.S_IMODE((output / "measurement.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((output / "plan-template.json").stat().st_mode) == 0o600
    template = json.loads((output / "plan-template.json").read_text())
    assert template["expected_capacity"] is None
    with pytest.raises(ValueError, match="already exists"):
        cli.write_measurement(
            MagicMock(), workspace_id=WORKSPACE, storage_root=tmp_path, output=output, deadline=FAR
        )
    with pytest.raises(RetainedStorageError, match="measurement_deadline"):
        cli.write_measurement(
            MagicMock(),
            workspace_id=WORKSPACE,
            storage_root=tmp_path,
            output=tmp_path / "evidence" / "late",
            deadline=monotonic() - 1,
        )
    assert not (tmp_path / "evidence" / "late").exists()


@pytest.mark.parametrize(
    ("environ", "argv", "message"),
    [
        pytest.param(
            {"UPLOAD_STORAGE_DIR": "/private/retained"},
            ["--workspace", str(WORKSPACE), "--output", "/private/new"],
            "MIGRATION_DATABASE_URL is required",
            id="no-database",
        ),
        pytest.param(
            {"MIGRATION_DATABASE_URL": "postgresql://x", "UPLOAD_STORAGE_DIR": "storage/uploads"},
            ["--workspace", str(WORKSPACE), "--output", "/private/new"],
            "absolute retained root",
            id="relative-root",
        ),
        pytest.param(
            {"MIGRATION_DATABASE_URL": "postgresql://x", "UPLOAD_STORAGE_DIR": "/private/retained"},
            ["--workspace", str(WORKSPACE), "--apply", "/private/plan.json"],
            "requires --expected-digest",
            id="apply-without-review",
        ),
        pytest.param(
            {"MIGRATION_DATABASE_URL": "postgresql://x", "UPLOAD_STORAGE_DIR": "/private/retained"},
            ["--workspace", str(WORKSPACE)],
            "requires --output",
            id="measurement-without-output",
        ),
        pytest.param(
            {"MIGRATION_DATABASE_URL": "postgresql://x", "UPLOAD_STORAGE_DIR": "/private/retained"},
            ["--workspace", str(WORKSPACE), "--output", "/private/new", "--actor", "me"],
            "cannot be used with a read-only",
            id="attribution-on-measurement",
        ),
    ],
)
def test_cli_refuses_incomplete_configuration_before_connecting(
    monkeypatch, capsys, environ, argv, message
):
    for name in ("MIGRATION_DATABASE_URL", "UPLOAD_STORAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["retained_storage", *argv])
    monkeypatch.setattr(cli, "create_engine", lambda url: pytest.fail("connected"))

    with pytest.raises(SystemExit) as exit_info:
        cli.main()

    assert exit_info.value.code == 2
    assert message in capsys.readouterr().err


def test_cli_apply_rejects_a_plan_for_another_workspace(monkeypatch, tmp_path, capsys):
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(_plan(tmp_path).model_dump_json())
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retained_storage",
            "--workspace",
            str(uuid4()),
            "--apply",
            str(plan_path),
            "--expected-digest",
            DIGEST,
            "--actor",
            "operator",
            "--reason",
            "synthetic",
        ],
    )
    monkeypatch.setattr(cli, "create_engine", lambda url: pytest.fail("connected"))

    with pytest.raises(SystemExit) as exit_info:
        cli.main()

    assert exit_info.value.code == 2
    assert "differs from the explicit workspace" in capsys.readouterr().err


def test_apply_refuses_a_mismatched_digest_before_touching_the_database(tmp_path):
    plan = _plan(tmp_path)
    db = MagicMock()

    with pytest.raises(ValueError, match="digest does not match"):
        operations.apply_plan(
            db,
            plan,
            storage_root=tmp_path,
            expected_digest=DIGEST,
            actor="operator",
            reason="synthetic",
        )
    db.execute.assert_not_called()
    assert os.path.isdir(tmp_path)


@pytest.fixture
def upload_capacity(guarded_database, tmp_path, monkeypatch):
    engine = create_engine(guarded_database.database_url)
    workspace_id = uuid4()
    with Session(engine) as db:
        db.add(Workspace(id=workspace_id, slug=str(workspace_id), name="Upload accounting fixture"))
        db.add(RetainedStorageCapacity(
            id=1, volume_device=tmp_path.stat().st_dev, minimum_free_bytes=100,
            reserved_bytes=0, measurement_digest=DIGEST,
        ))
        db.commit()
    monkeypatch.setattr(storage.os, "statvfs", lambda _: SimpleNamespace(f_bavail=1000, f_frsize=1))
    try:
        yield engine, workspace_id, tmp_path
    finally:
        engine.dispose()


def _reserve_upload(fixture, *, max_bytes=200, request_id=None):
    engine, workspace_id, root = fixture
    return storage.reserve_retained_upload(
        engine, workspace_id=workspace_id, request_id=request_id or uuid4(),
        max_bytes=max_bytes, storage_root=root,
    )


def _upload_state(fixture, reservation_id):
    engine, _, _ = fixture
    with Session(engine) as db:
        capacity = db.get_one(RetainedStorageCapacity, 1)
        reservation = db.get_one(ScientificStorageReservation, reservation_id)
        return capacity.reserved_bytes, reservation.remaining_bytes, reservation.state


@pytest.mark.integration
def test_volume_floor_includes_other_unwritten_reservations(upload_capacity):
    first = _reserve_upload(upload_capacity, max_bytes=700)
    with pytest.raises(RetainedStorageError) as refused:
        _reserve_upload(upload_capacity, max_bytes=201)
    assert refused.value.code == "retained_capacity_exhausted"
    assert refused.value.detail == {"requested_bytes": 201, "available_bytes": 200}
    assert _upload_state(upload_capacity, first) == (700, 700, "active")
    second = _reserve_upload(upload_capacity, max_bytes=200)
    assert _upload_state(upload_capacity, second) == (900, 200, "active")


@pytest.mark.integration
def test_duplicate_admission_cannot_share_one_writers_reservation(upload_capacity):
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    with pytest.raises(RetainedStorageError) as refused:
        _reserve_upload(upload_capacity, request_id=request_id)
    assert refused.value.code == "retained_reservation_already_used"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    with Session(upload_capacity[0]) as db:
        assert db.query(ScientificStorageReservation).count() == 1


@pytest.mark.integration
def test_unconfigured_legacy_upload_only_when_responses_disabled(
    guarded_database, tmp_path, monkeypatch
):
    engine = create_engine(guarded_database.database_url)
    try:
        for enabled in (False, True):
            monkeypatch.setattr(storage, "configured_capabilities", lambda: {"responses": enabled})
            if enabled:
                with pytest.raises(RetainedStorageError) as refused:
                    storage.reserve_retained_upload(
                        engine, workspace_id=uuid4(), request_id=uuid4(),
                        max_bytes=200, storage_root=tmp_path,
                    )
                assert refused.value.code == "retained_capacity_unconfigured"
            else:
                assert storage.reserve_retained_upload(
                    engine, workspace_id=uuid4(), request_id=uuid4(),
                    max_bytes=200, storage_root=tmp_path,
                ) is None
        with Session(engine) as db:
            assert db.query(ScientificStorageReservation).count() == 0
    finally:
        engine.dispose()


@pytest.mark.integration
def test_unknown_or_incomplete_cleanup_keeps_reservation(upload_capacity):
    engine, _, root = upload_capacity
    reservation = _reserve_upload(upload_capacity)
    storage.abandon_retained_upload(engine, reservation, storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    path = root / "data.csv"
    path.write_bytes(b"retained")
    with pytest.raises(RetainedStorageError) as refused:
        storage.abandon_retained_upload(engine, reservation, cleaned_paths=(path,), storage_root=root)
    assert refused.value.code == "retained_cleanup_incomplete"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    path.unlink()
    storage.abandon_retained_upload(engine, reservation, cleaned_paths=(path,), storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (0, 0, "abandoned")


@pytest.mark.integration
@pytest.mark.parametrize("reference", ["file_path", "synthetic_truth_path"])
@pytest.mark.parametrize("absolute", [False, True])
def test_cleanup_checks_absolute_and_relative_persisted_upload_paths(
    upload_capacity, reference, absolute
):
    engine, workspace_id, root = upload_capacity
    reservation = _reserve_upload(upload_capacity)
    path = root / "source" / "data.csv"
    persisted = str(path) if absolute else str(path.relative_to(root))
    with Session(engine) as db:
        db.add(UploadedFile(
            id=uuid4(), workspace_id=workspace_id, filename="data.csv", file_size=1,
            file_path=persisted if reference == "file_path" else "source/original.csv",
            upload_metadata={"synthetic_truth_path": persisted} if reference != "file_path" else {},
        ))
        db.commit()
    with pytest.raises(RetainedStorageError) as refused:
        storage.abandon_retained_upload(engine, reservation, cleaned_paths=(path,), storage_root=root)
    assert refused.value.code == "retained_cleanup_referenced"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")


@pytest.mark.integration
def test_finish_checks_aggregate_artifacts_and_keeps_charge_when_one_is_missing(
    upload_capacity, monkeypatch
):
    engine, _, root = upload_capacity
    reservation = _reserve_upload(upload_capacity)
    paths = (root / "data.csv", root / "truth.json", root / ".fermplot-source.json")
    paths[0].write_bytes(b"x" * 100)
    paths[1].write_bytes(b"y" * 100)
    with pytest.raises(FileNotFoundError):
        storage.finish_retained_upload(engine, reservation, retained_paths=paths, storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    paths[2].write_bytes(b"marker")
    with pytest.raises(RetainedStorageError) as refused:
        storage.finish_retained_upload(engine, reservation, retained_paths=paths, storage_root=root)
    assert refused.value.code == "retained_reservation_exceeded"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    paths[0].write_bytes(b"x")

    def failed_sync(_descriptor):
        raise OSError("durability unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "fsync", failed_sync)
        with pytest.raises(OSError, match="durability unavailable"):
            storage.finish_retained_upload(engine, reservation, retained_paths=paths, storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    storage.finish_retained_upload(engine, reservation, retained_paths=paths, storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (0, 0, "published")
    assert [path.read_bytes() for path in paths] == [b"x", b"y" * 100, b"marker"]


@pytest.mark.integration
def test_finish_rejects_symlinked_source_ancestor_before_accounting(upload_capacity):
    engine, _, root = upload_capacity
    reservation = _reserve_upload(upload_capacity)
    original = root / "original"
    original.mkdir()
    (original / "data.csv").write_bytes(b"source")
    (root / "source").symlink_to(original, target_is_directory=True)
    with pytest.raises(RetainedStorageError) as refused:
        storage.finish_retained_upload(
            engine, reservation, retained_paths=(root / "source" / "data.csv",), storage_root=root,
        )
    assert refused.value.code == "retained_path_invalid"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    assert (original / "data.csv").read_bytes() == b"source"


@pytest.mark.integration
def test_cleanup_acquires_file_exclusion_before_accounting(upload_capacity):
    engine, _, root = upload_capacity
    reservation = _reserve_upload(upload_capacity)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with storage.retained_file_exclusion(root, whole_volume=True), Session(engine) as blocker:
            blocker.scalar(select(RetainedStorageCapacity).with_for_update())
            future = pool.submit(
                storage.abandon_retained_upload, engine, reservation,
                cleaned_paths=(), storage_root=root,
            )
            with pytest.raises(RetainedStorageError) as refused:
                future.result(timeout=3)
            assert refused.value.code == "retained_storage_busy"
            blocker.rollback()
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    storage.abandon_retained_upload(engine, reservation, cleaned_paths=(), storage_root=root)
    assert _upload_state(upload_capacity, reservation) == (0, 0, "abandoned")


def test_reconcile_cli_refuses_a_cutoff_that_could_reach_open_writers(monkeypatch, capsys):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", "/private/retained")
    monkeypatch.setattr(sys, "argv", ["retained_reconcile", "--apply", "--older-than-hours", "0"])
    monkeypatch.setattr(reconcile_cli, "create_engine", lambda url: pytest.fail("connected"))

    with pytest.raises(SystemExit) as exit_info:
        reconcile_cli.main()

    assert exit_info.value.code == 2
    assert "--older-than-hours must be at least 1" in capsys.readouterr().err


def _reconcile(fixture, *, apply, older_than=timedelta(0)):
    engine, _, root = fixture
    return [
        (result.outcome, result.reason)
        for result in storage.reconcile_upload_reservations(
            engine, storage_root=root, older_than=older_than, apply=apply
        )
    ]


def _committed_upload(fixture, request_id, *, file_path="source/data.csv", truth=None):
    engine, workspace_id, _ = fixture
    with Session(engine) as db:
        db.add(UploadedFile(
            id=request_id, workspace_id=workspace_id, filename="data.csv", file_size=1,
            file_path=file_path, upload_metadata={"synthetic_truth_path": truth},
        ))
        db.commit()


@pytest.mark.integration
def test_reconciler_publishes_a_committed_upload_only_when_applied(upload_capacity):
    _, _, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    (root / "source").mkdir()
    (root / "source" / "data.csv").write_bytes(b"x" * 120)
    (root / "source" / "truth.json").write_bytes(b"y" * 30)
    _committed_upload(upload_capacity, request_id, truth="source/truth.json")

    assert _reconcile(upload_capacity, apply=False) == [("published", None)]
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    assert _reconcile(upload_capacity, apply=True) == [("published", None)]
    assert _upload_state(upload_capacity, reservation) == (0, 0, "published")
    assert _reconcile(upload_capacity, apply=True) == []


@pytest.mark.integration
def test_reconciler_abandons_an_upload_that_left_no_row_and_no_file(upload_capacity):
    reservation = _reserve_upload(upload_capacity)

    assert _reconcile(upload_capacity, apply=True) == [("abandoned", None)]
    assert _upload_state(upload_capacity, reservation) == (0, 0, "abandoned")


@pytest.mark.integration
def test_reconciler_never_abandons_an_upload_its_writer_published_meanwhile(
    upload_capacity, monkeypatch
):
    engine, _, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    plan = storage._plan_upload_reconciliation

    def writer_finishes_after_planning(db, planned, storage_root):
        outcome = plan(db, planned, storage_root)
        (root / "source").mkdir()
        (root / "source" / "data.csv").write_bytes(b"x" * 120)
        _committed_upload(upload_capacity, request_id)
        storage.finish_retained_upload(
            engine, reservation, retained_paths=(root / "source" / "data.csv",), storage_root=root
        )
        return outcome

    monkeypatch.setattr(storage, "_plan_upload_reconciliation", writer_finishes_after_planning)

    assert _reconcile(upload_capacity, apply=True) == [
        ("needs_operator", "retained_reservation_mismatch")
    ]
    assert _upload_state(upload_capacity, reservation) == (0, 0, "published")


@pytest.mark.integration
def test_reconciler_leaves_reservations_younger_than_the_cutoff(upload_capacity):
    reservation = _reserve_upload(upload_capacity)

    assert _reconcile(upload_capacity, apply=True, older_than=timedelta(hours=1)) == []
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")


def _tree(root):
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _failed_cleanup(fixture, request_id, path):
    engine, workspace_id, _ = fixture
    with Session(engine) as db:
        log_event(
            db, ctx=AuditContext.system(), action=AuditAction.DELETE,
            target_type=TargetType.UPLOAD, target_id=str(request_id),
            workspace_id=workspace_id, strict=True,
            after={"outcome": "cleanup_failed", "path": path},
        )
        db.commit()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("leftover", "reason"),
    [
        pytest.param("sidecar", "writer_files_present", id="corpus-identity-marker"),
        pytest.param("dotfile", "writer_files_present", id="other-dotfile"),
        pytest.param("nested", "writer_files_present", id="nested-directory"),
        pytest.param("symlink", "writer_files_present", id="symlinked-file"),
        pytest.param("failed_cleanup", "writer_files_present", id="failed-cleanup-elsewhere"),
        pytest.param("referenced", "retained_cleanup_referenced", id="file-another-row-names"),
        pytest.param(
            "absolute", "retained_cleanup_referenced", id="file-a-legacy-absolute-row-names"
        ),
        pytest.param("missing", "retained_file_missing", id="committed-row-without-file"),
        pytest.param("oversized", "retained_reservation_exceeded", id="file-over-ceiling"),
    ],
)
def test_reconciler_lists_what_it_cannot_prove_and_keeps_the_charge(
    upload_capacity, leftover, reason
):
    engine, workspace_id, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    owner = root / str(request_id)
    if leftover != "missing":
        owner.mkdir()
        (owner / "data.csv").write_bytes(b"x" * 201 if leftover == "oversized" else b"rows")
    if leftover == "sidecar":
        (owner / ".fermplot-source.json").write_text('{"data_source_id": "x"}')
    elif leftover == "dotfile":
        (owner / ".data.csv").write_bytes(b"hidden")
    elif leftover == "nested":
        (owner / "inner").mkdir()
    elif leftover == "symlink":
        (root / "kept.csv").write_bytes(b"kept")
        (owner / "link.csv").symlink_to(root / "kept.csv")
    elif leftover == "failed_cleanup":
        (root / "other-source").mkdir()
        (root / "other-source" / "data.csv").write_bytes(b"orphan")
        _failed_cleanup(upload_capacity, request_id, "other-source/data.csv")
    elif leftover in {"referenced", "absolute"}:
        recorded = f"{request_id}/data.csv"
        if leftover == "absolute":
            recorded = f"/app/storage/uploads/{request_id}/data.csv"
        with Session(engine) as db:
            db.add(UploadedFile(
                id=uuid4(), workspace_id=workspace_id, filename="data.csv", file_size=4,
                file_path=recorded, status="completed",
            ))
            db.commit()
    elif leftover in {"missing", "oversized"}:
        _committed_upload(upload_capacity, request_id, file_path=f"{request_id}/data.csv")
    before = _tree(root)

    assert _reconcile(upload_capacity, apply=True) == [("needs_operator", reason)]
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    assert _tree(root) == before


@pytest.mark.integration
def test_reconciler_removes_only_a_row_less_writers_own_files_before_abandoning(
    upload_capacity,
):
    engine, _, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    (root / str(request_id)).mkdir()
    (root / str(request_id) / "data.csv").write_bytes(b"rows")
    (root / f"{request_id}_k3j.csv.tmp").write_bytes(b"partial")
    (root / "screening-imports" / str(request_id)).mkdir(parents=True)
    (root / "screening-imports" / str(request_id) / "plate.csv").write_bytes(b"plate")
    _failed_cleanup(upload_capacity, request_id, f"{request_id}/data.csv")
    (root / "neighbour").mkdir()
    (root / "neighbour" / "data.csv").write_bytes(b"rows")
    other = uuid4()
    (root / f"{other}_other.csv.tmp").write_bytes(b"someone else")
    expected_removal = (
        f"{request_id}/data.csv",
        f"screening-imports/{request_id}/plate.csv",
        f"{request_id}_k3j.csv.tmp",
        f"{request_id}",
        f"screening-imports/{request_id}",
    )
    before = _tree(root)

    dry_run = storage.reconcile_upload_reservations(
        engine, storage_root=root, older_than=timedelta(0), apply=False
    )
    assert [(r.outcome, r.reason, r.removed_paths) for r in dry_run] == [
        ("abandoned", None, expected_removal)
    ]
    assert _tree(root) == before
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")

    applied = storage.reconcile_upload_reservations(
        engine, storage_root=root, older_than=timedelta(0), apply=True
    )
    assert [(r.outcome, r.reason, r.removed_paths) for r in applied] == [
        ("abandoned", None, expected_removal)
    ]
    assert _tree(root) == sorted(
        ["neighbour", "neighbour/data.csv", "screening-imports", f"{other}_other.csv.tmp"]
    )
    assert _upload_state(upload_capacity, reservation) == (0, 0, "abandoned")


@pytest.mark.integration
def test_concurrent_identical_uploads_keep_the_committed_blob(upload_capacity):
    _, _, root = upload_capacity
    committed, crashed = uuid4(), uuid4()
    committed_reservation = _reserve_upload(upload_capacity, request_id=committed)
    crashed_reservation = _reserve_upload(upload_capacity, request_id=crashed)
    for request_id in (committed, crashed):
        (root / str(request_id)).mkdir()
        (root / str(request_id) / "data.csv").write_bytes(b"identical rows")
    _committed_upload(upload_capacity, committed, file_path=f"{committed}/data.csv")

    assert sorted(_reconcile(upload_capacity, apply=True)) == [
        ("abandoned", None), ("published", None)
    ]
    assert (root / str(committed) / "data.csv").read_bytes() == b"identical rows"
    assert not (root / str(crashed)).exists()
    assert _upload_state(upload_capacity, committed_reservation)[2] == "published"
    assert _upload_state(upload_capacity, crashed_reservation)[2] == "abandoned"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("meanwhile", "reason"),
    [
        pytest.param("row", "retained_cleanup_referenced", id="writer-row-committed"),
        pytest.param("file", "retained_cleanup_incomplete", id="new-file-in-directory"),
    ],
)
def test_reconciler_rechecks_ownership_before_removing(
    upload_capacity, monkeypatch, meanwhile, reason
):
    _, _, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    (root / str(request_id)).mkdir()
    (root / str(request_id) / "data.csv").write_bytes(b"rows")
    plan = storage._plan_upload_reconciliation

    def change_after_planning(db, planned, storage_root):
        outcome = plan(db, planned, storage_root)
        if meanwhile == "row":
            _committed_upload(upload_capacity, request_id, file_path=f"{request_id}/data.csv")
        else:
            (root / str(request_id) / "late.csv").write_bytes(b"late")
        return outcome

    monkeypatch.setattr(storage, "_plan_upload_reconciliation", change_after_planning)

    assert _reconcile(upload_capacity, apply=True) == [("needs_operator", reason)]
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")
    if meanwhile == "row":
        assert (root / str(request_id) / "data.csv").read_bytes() == b"rows"


@pytest.mark.integration
def test_reconciler_leaves_files_alone_while_a_writer_holds_the_volume(upload_capacity):
    _, _, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    (root / str(request_id)).mkdir()
    (root / str(request_id) / "data.csv").write_bytes(b"rows")

    with storage.retained_file_exclusion(root):
        assert _reconcile(upload_capacity, apply=True) == [
            ("needs_operator", "retained_storage_busy")
        ]

    assert (root / str(request_id) / "data.csv").read_bytes() == b"rows"
    assert _upload_state(upload_capacity, reservation) == (200, 200, "active")


@pytest.mark.integration
def test_a_directory_sync_failure_keeps_the_charge_and_the_run_going(
    upload_capacity, monkeypatch
):
    _, _, root = upload_capacity
    failing, clean = uuid4(), uuid4()
    failing_reservation = _reserve_upload(upload_capacity, request_id=failing)
    clean_reservation = _reserve_upload(upload_capacity, request_id=clean)
    (root / str(failing)).mkdir()
    (root / str(failing) / "data.csv").write_bytes(b"rows")

    def fail_sync(path):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(storage, "fsync_directory", fail_sync)

    assert sorted(_reconcile(upload_capacity, apply=True)) == [
        ("abandoned", None), ("needs_operator", "retained_cleanup_incomplete")
    ]
    assert _upload_state(upload_capacity, failing_reservation)[2] == "active"
    assert _upload_state(upload_capacity, clean_reservation)[2] == "abandoned"


@pytest.mark.integration
def test_a_relative_row_naming_a_different_file_with_the_same_name_does_not_block(
    upload_capacity,
):
    engine, workspace_id, root = upload_capacity
    request_id = uuid4()
    reservation = _reserve_upload(upload_capacity, request_id=request_id)
    (root / f"{request_id}_abc.csv.tmp").write_bytes(b"partial")
    with Session(engine) as db:
        db.add(UploadedFile(
            id=uuid4(), workspace_id=workspace_id, filename="x.csv", file_size=1,
            file_path=f"screening-imports/{uuid4()}/{request_id}_abc.csv.tmp",
            status="completed",
        ))
        db.commit()

    assert _reconcile(upload_capacity, apply=True) == [("abandoned", None)]
    assert not (root / f"{request_id}_abc.csv.tmp").exists()
    assert _upload_state(upload_capacity, reservation) == (0, 0, "abandoned")


GIB = 1024**3


@pytest.fixture
def approval(guarded_database, tmp_path, monkeypatch, api_client):
    from app.db.database import get_db
    from app.models.domain import User
    from app.schemas.auth import Principal

    for name, value in {
        "ENV": "development",
        "AUTH_MODE": "disabled",
        "JWT_SECRET": "retained-approval-suite-secret-of-enough-length",
        "EMAIL_BACKEND": "console",
        "FEATURE_PLANNING_ENABLED": "true",
        "FEATURE_RESPONSES_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        storage.os,
        "statvfs",
        lambda _: SimpleNamespace(f_blocks=64 * GIB, f_bavail=32 * GIB, f_frsize=1),
    )
    engine = create_engine(guarded_database.database_url)
    operator_id = uuid4()
    with Session(engine) as db:
        db.add(User(id=operator_id, email="operator@example.com", display_name="Operator",
                    is_active=True))
        db.commit()

    def session():
        with Session(engine) as db:
            yield db

    operator = Principal(
        id=operator_id, display_name="Operator", principal_type="user",
        roles=["admin"], platform_roles=["admin"], registered=True,
    )
    client = api_client(principal=operator, overrides={get_db: session})
    try:
        yield SimpleNamespace(client=client, engine=engine, root=tmp_path)
    finally:
        engine.dispose()


def _configure_capacity(fixture):
    with Session(fixture.engine) as db:
        db.add(RetainedStorageCapacity(
            id=1, volume_device=fixture.root.stat().st_dev, minimum_free_bytes=0,
            reserved_bytes=0, measurement_digest=DIGEST,
        ))
        db.commit()


def _approve(fixture) -> tuple[UUID, UUID]:
    from app.models.domain import AccessRequest

    with Session(fixture.engine) as db:
        request = AccessRequest(
            email=f"{uuid4().hex}@example.com", display_name="Ada Lovelace",
            organization=f"Lab {uuid4().hex[:8]}", status="pending",
            created_at=datetime.now(timezone.utc),
        )
        db.add(request)
        db.commit()
        request_id = request.id
    response = fixture.client.post(
        f"/api/access-requests/{request_id}/approve", json={"grant_demo_workspace": False}
    )
    assert response.status_code == 200, response.text
    user = response.json()["user"]
    [membership] = user["memberships"]
    return UUID(user["id"]), UUID(membership["workspace_id"])


def _reserve_scalar(fixture, user_id: UUID, workspace_id: UUID) -> UUID:
    from app.schemas.auth import Principal, WorkspaceAccess

    member = Principal(
        id=user_id, display_name="Ada Lovelace", principal_type="user", roles=[],
        registered=True, active_workspace=WorkspaceAccess(id=workspace_id, slug="lab", name="Lab", role="admin"),
    )
    return storage.reserve_scientific_storage(
        fixture.engine, member, request_id=uuid4(), attempt_id=uuid4(),
        max_bytes=storage.MAX_RETAINED_BYTES, storage_root=fixture.root,
    )


def _budget_audits(fixture, workspace_id: UUID):
    from app.models.domain import AuditLog

    with Session(fixture.engine) as db:
        return list(db.scalars(
            select(AuditLog)
            .where(AuditLog.target_id == f"budget:{workspace_id}")
            .order_by(AuditLog.id)
        ))


def _apply_operator_plan(fixture, workspace_id: UUID, *, limit: int):
    with Session(fixture.engine) as db:
        measurement = operations.measure(
            db, workspace_id=workspace_id, storage_root=fixture.root, deadline=FAR
        )
    template = plan_template(measurement)
    template.update(
        minimum_free_bytes=GIB, retained_limit_bytes=limit,
        rationale="Explicit synthetic test allowance, not deployment approval",
    )
    plan = RetainedStoragePlan.model_validate_json(json.dumps(template))
    with storage.retained_file_exclusion(fixture.root, whole_volume=True):
        with Session(fixture.engine) as db, db.begin():
            return operations.apply_plan(
                db, plan, storage_root=fixture.root, expected_digest=document_digest(plan),
                actor="Synthetic operator", reason=plan.rationale,
            )


@pytest.mark.integration
def test_approval_grants_the_default_allowance_with_an_audit_row(approval, monkeypatch):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(8 * GIB))
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)

    reservation_id = _reserve_scalar(approval, user_id, workspace_id)

    with Session(approval.engine) as db:
        assert db.get_one(ScientificStorageReservation, reservation_id).workspace_id == workspace_id
    [audit] = _budget_audits(approval, workspace_id)
    assert audit.action == "create"
    assert audit.after_json["retained_limit_bytes"] == 8 * GIB


@pytest.mark.integration
def test_approval_without_a_default_allowance_leaves_the_workspace_unconfigured(
    approval, monkeypatch
):
    monkeypatch.delenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", raising=False)
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)

    with pytest.raises(RetainedStorageError) as refused:
        _reserve_scalar(approval, user_id, workspace_id)

    assert refused.value.code == "retained_capacity_unconfigured"
    assert _budget_audits(approval, workspace_id) == []


@pytest.mark.integration
def test_approval_before_capacity_grants_nothing_and_the_first_apply_still_succeeds(
    approval, monkeypatch
):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(8 * GIB))
    user_id, workspace_id = _approve(approval)
    assert _budget_audits(approval, workspace_id) == []

    applied = _apply_operator_plan(approval, workspace_id, limit=4 * GIB)

    assert applied.applied and applied.budget.retained_limit_bytes == 4 * GIB
    _reserve_scalar(approval, user_id, workspace_id)


@pytest.mark.integration
def test_an_operator_plan_raises_an_automatically_granted_allowance(approval, monkeypatch):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(2 * GIB))
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)
    _reserve_scalar(approval, user_id, workspace_id)
    with pytest.raises(RetainedStorageError) as refused:
        _reserve_scalar(approval, user_id, workspace_id)
    assert refused.value.code == "retained_capacity_exhausted"

    applied = _apply_operator_plan(approval, workspace_id, limit=8 * GIB)

    assert applied.applied and applied.budget.retained_limit_bytes == 8 * GIB
    _reserve_scalar(approval, user_id, workspace_id)
    assert [row.action for row in _budget_audits(approval, workspace_id)] == ["create", "update"]
