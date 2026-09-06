"""Measured retained capacity: exact-byte documents, headroom arithmetic and apply gating."""

import json
import os
import stat
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.db import retained_storage as cli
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
from app.services import retained_storage_operations as operations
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

WORKSPACE = UUID("00000000-0000-4000-8000-00000000000a")
DIGEST = "a" * 64


def _totals(**overrides):
    values = dict(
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
        volume_reservations=_totals(active_remaining_bytes=reserve),
        workspace_reservations=_totals(),
        volume_ledger=_ledger(),
        workspace_ledger=_ledger(),
        other_budgets=(),
        unledgered_chunk_bytes=0,
    )


def _plan(tmp_path, *, floor=100_000, limit=200_000, **overrides):
    template = plan_template(_measurement(tmp_path))
    template.update(
        minimum_free_bytes=floor,
        retained_limit_bytes=limit,
        rationale="synthetic fixture allowance chosen from measured headroom",
    )
    template.update(overrides)
    return RetainedStoragePlan.model_validate_json(json.dumps(template))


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


def _state(**overrides):
    values = dict(
        capacity=None,
        budget=None,
        volume_remaining_bytes=0,
        workspace_blob_bytes=0,
        workspace_scalar_remaining_bytes=0,
    )
    values.update(overrides)
    return AccountingState(**values)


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
    )
    assert decide(plan, applied, device=device) == "already_applied"
    with pytest.raises(ValueError, match="fresh-target restore"):
        decide(plan, _state(), device=device + 1)
    with pytest.raises(ValueError, match="sums changed"):
        decide(plan, _state(volume_remaining_bytes=512), device=device)
    other_floor = _state(
        capacity=applied.capacity.model_copy(update={"minimum_free_bytes": 1}),
        budget=applied.budget,
    )
    with pytest.raises(ValueError, match="differ from both"):
        decide(plan, other_floor, device=device)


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


def test_unledgered_chunk_bytes_counts_only_files_no_blob_claims(tmp_path):
    tree = tmp_path / ".scientific-inputs" / str(WORKSPACE) / "ab"
    tree.mkdir(parents=True)
    (tree / ("ab" + "c" * 62)).write_bytes(b"ledgered")
    (tree / ".pending-x").write_bytes(b"pending bytes")
    (tree / "link").symlink_to(tree / ".pending-x")
    db = MagicMock()
    db.execute.return_value.scalars.return_value = [
        f".scientific-inputs/{WORKSPACE}/ab/ab{'c' * 62}"
    ]

    assert unledgered_chunk_bytes(db, tmp_path) == len(b"pending bytes")


def test_measurement_directory_is_private_and_never_overwritten(tmp_path, monkeypatch):
    measurement = _measurement(tmp_path)
    monkeypatch.setattr(cli, "measure", lambda db, *, workspace_id, storage_root: measurement)
    output = tmp_path / "evidence" / "measurement-1"

    report = cli.write_measurement(
        MagicMock(), workspace_id=WORKSPACE, storage_root=tmp_path, output=output
    )

    assert report["measurement_digest"] == document_digest(measurement)
    assert stat.S_IMODE((output / "measurement.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((output / "plan-template.json").stat().st_mode) == 0o600
    template = json.loads((output / "plan-template.json").read_text())
    assert template["expected_capacity"] is None
    with pytest.raises(ValueError, match="already exists"):
        cli.write_measurement(
            MagicMock(), workspace_id=WORKSPACE, storage_root=tmp_path, output=output
        )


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
