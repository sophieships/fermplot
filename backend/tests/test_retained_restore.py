"""Fresh-target restore: reviewed TOC omission, confined files, reviewed binding and guards."""

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.db import retained_restore as cli
from app.db.retained_restore import database_address, fresh_destination_root
from app.db.test_database import TestDatabaseSafetyError
from app.schemas.retained_storage_configuration import RestoreBindingPlan
from app.services.retained_backup import (
    CopiedFile,
    RetainedBackupError,
    publish_bundle,
    read_bundle_manifest,
    write_file_inventory,
)
from app.services.retained_restore import (
    RetainedRestoreError,
    binding_template,
    check_binding_plan,
    compare_restored_context,
    derive_restore_list,
    list_command,
    measure_destination,
    restore_command,
    restore_files,
)
from app.services.retained_storage import RetainedStorageError
from app.services.retained_storage_operations import document_digest

OWNER_URL = make_url("postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs")
NEVER = lambda: None  # noqa: E731
DESTINATION = "localhost:5532/fermplot_test_fs_restore"
LISTING = """;
; Archive created at 2026-09-05 12:00:00 UTC
;
215; 1259 16400 TABLE public retained_storage_capacity fermplot
216; 1259 16410 TABLE public scientific_storage_reservations fermplot
3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot
3401; 0 16410 TABLE DATA public scientific_storage_reservations fermplot
3402; 0 16420 TABLE DATA public alembic_version fermplot
"""


def test_restore_list_omits_exactly_the_capacity_data_entry():
    derived = derive_restore_list(LISTING)

    lines = derived.splitlines()
    assert ";3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot" in lines
    assert "215; 1259 16400 TABLE public retained_storage_capacity fermplot" in lines
    assert "3401; 0 16410 TABLE DATA public scientific_storage_reservations fermplot" in lines
    assert "3402; 0 16420 TABLE DATA public alembic_version fermplot" in lines
    assert len(lines) == len(LISTING.splitlines())


@pytest.mark.parametrize(
    ("listing", "found"),
    [
        (
            LISTING.replace(
                "3400; 0 16400 TABLE DATA public retained_storage_capacity fermplot\n", ""
            ),
            0,
        ),
        (LISTING + "3403; 0 16400 TABLE DATA public retained_storage_capacity other\n", 2),
    ],
)
def test_restore_list_refuses_any_other_capacity_entry_count(listing, found):
    with pytest.raises(RetainedRestoreError, match=f"found {found}"):
        derive_restore_list(listing)


def test_restore_commands_keep_triggers_and_hide_the_password():
    command = restore_command(
        OWNER_URL, dump_path="/bundle/database.dump", list_path="/l/restore.list"
    )

    assert command == [
        "pg_restore",
        "--no-owner",
        "--exit-on-error",
        "--single-transaction",
        "--use-list=/l/restore.list",
        "--dbname",
        "postgresql://fermplot@localhost:5532/fermplot_test_fs",
        "/bundle/database.dump",
    ]
    assert list_command("/bundle/database.dump") == [
        "pg_restore",
        "--list",
        "/bundle/database.dump",
    ]


def _capacity(device=7):
    return {
        "volume_device": device,
        "minimum_free_bytes": 1,
        "reserved_bytes": 400,
        "measurement_digest": "e" * 64,
    }


def _context(**overrides):
    context = {
        "capacity": None,
        "schema_revision": "retained_inputs_20260905_01",
        "catalogue_epoch": 3,
        "catalogue_fingerprint": "f" * 64,
        "counts": {"blobs": 1, "manifests": 1},
        "reservations": {"active": {"count": 1, "remaining_bytes": 400}},
        "remaining_bytes": 400,
        "budgets": [],
    }
    context.update(overrides)
    return context


def test_restored_context_must_match_the_source_except_the_absent_capacity_row():
    source = _context(capacity=_capacity())

    compare_restored_context(_context(), source)
    with pytest.raises(RetainedRestoreError, match="refusing to relabel"):
        compare_restored_context(_context(capacity=_capacity(9)), source)
    with pytest.raises(RetainedRestoreError, match="counts differs"):
        compare_restored_context(_context(counts={"blobs": 0, "manifests": 1}), source)
    with pytest.raises(RetainedRestoreError, match="remaining_bytes differs"):
        compare_restored_context(_context(remaining_bytes=0), source)


def _bundle(tmp_path, entries, *, capacity=True, source_root="/app/storage/uploads"):
    staging = tmp_path / ".bundle.staging"
    (staging / "files").mkdir(parents=True)
    copied = []
    for key, payload in entries:
        if payload is not None:
            target = staging / "files" / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        digest = hashlib.sha256(payload or b"").hexdigest()
        copied.append(CopiedFile(key, "original_upload", digest, len(payload or b""), None))
    (staging / "database.dump").write_bytes(b"PGDMP synthetic")
    inventory = write_file_inventory(copied, staging / "files.jsonl", checkpoint=NEVER)
    output = tmp_path / "bundle"
    publish_bundle(
        staging,
        output,
        backup_id=uuid4(),
        started_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        window_seconds=600,
        context=_context(capacity=_capacity() if capacity else None),
        admitted={"projected_files": len(copied)},
        storage_root=Path(source_root),
        source_address="localhost:5532/fermplot_test_fs",
        exclusion_held=True,
        inventory=inventory,
        unavailable=[],
        checkpoint=NEVER,
    )
    return output


def test_restored_files_are_reverified_and_counted_against_the_manifest(tmp_path):
    bundle = _bundle(tmp_path, [("s/run.csv", b"Time,Probe\n0,1\n")])
    destination = tmp_path / "restored-root"

    assert restore_files(bundle, destination, expected_count=1, checkpoint=NEVER) == (1, 15)
    assert (destination / "s" / "run.csv").read_bytes() == b"Time,Probe\n0,1\n"
    with pytest.raises(RetainedRestoreError, match="shorter than its manifest"):
        restore_files(bundle, tmp_path / "r2", expected_count=2, checkpoint=NEVER)
    (bundle / "files" / "s" / "run.csv").write_bytes(b"corrupted")
    with pytest.raises(RetainedBackupError, match="digest differs"):
        restore_files(bundle, tmp_path / "r3", expected_count=1, checkpoint=NEVER)


@pytest.mark.parametrize(
    ("entries", "error", "message"),
    [
        pytest.param(
            [("../escape.csv", None)], RetainedStorageError, "path_invalid", id="traversal"
        ),
        pytest.param([("/etc/passwd", None)], RetainedStorageError, "path_invalid", id="absolute"),
        pytest.param(
            [("s/a.csv", b"x"), ("s/a.csv", b"x")],
            RetainedRestoreError,
            "repeats a key",
            id="duplicate",
        ),
    ],
)
def test_inventory_keys_are_confined_to_both_roots(tmp_path, entries, error, message):
    bundle = _bundle(tmp_path, entries)
    destination = tmp_path / "restored-root"

    with pytest.raises(error, match=message):
        restore_files(bundle, destination, expected_count=len(entries), checkpoint=NEVER)
    assert not (tmp_path / "escape.csv").exists()
    assert not (destination / "etc").exists()


def test_symlinked_bundle_file_is_refused_before_copy(tmp_path):
    bundle = _bundle(tmp_path, [("s/link.csv", None)])
    (bundle / "files" / "s").mkdir(parents=True)
    (tmp_path / "outside.csv").write_bytes(b"outside")
    (bundle / "files" / "s" / "link.csv").symlink_to(tmp_path / "outside.csv")

    with pytest.raises(RetainedStorageError, match="path_invalid"):
        restore_files(bundle, tmp_path / "restored-root", expected_count=1, checkpoint=NEVER)


def test_destination_root_may_reuse_the_source_mount_path_but_must_be_empty(tmp_path):
    same_path = tmp_path / "app" / "storage" / "uploads"
    fresh = fresh_destination_root(same_path)
    assert fresh == same_path.absolute() and not any(fresh.iterdir())

    (fresh / "left-over").write_bytes(b"x")
    with pytest.raises(RetainedRestoreError, match="new or empty"):
        fresh_destination_root(same_path)
    (tmp_path / "link").symlink_to(tmp_path / "app", target_is_directory=True)
    with pytest.raises(RetainedRestoreError, match="symlink"):
        fresh_destination_root(tmp_path / "link")


def _binding_plan(bundle, destination, **overrides):
    manifest = read_bundle_manifest(bundle)
    measurement = measure_destination(
        manifest, destination_root=destination, destination_address=DESTINATION
    )
    template = binding_template(measurement)
    template.update(minimum_free_bytes=1024, rationale="synthetic fixture floor for a test volume")
    template.update(overrides)
    return manifest, RestoreBindingPlan.model_validate_json(json.dumps(template))


def test_destination_binding_needs_its_own_reviewed_measurement_not_the_source_approval(tmp_path):
    bundle = _bundle(tmp_path, [("s/run.csv", b"x")])
    destination = fresh_destination_root(tmp_path / "restored-root")
    manifest, plan = _binding_plan(bundle, destination)

    digest, device, available = check_binding_plan(
        plan,
        expected_digest=document_digest(plan),
        manifest=manifest,
        destination_root=destination,
        destination_address=DESTINATION,
    )

    assert (digest, device) == (document_digest(plan), destination.stat().st_dev)
    assert digest != manifest["source"]["capacity"]["measurement_digest"]
    assert plan.source_capacity.model_dump(mode="json") == manifest["source"]["capacity"]
    assert plan.required_reserve_bytes == 400 and available > 0
    assert measure_destination(
        read_bundle_manifest(_bundle(tmp_path / "no-capacity", [], capacity=False)),
        destination_root=destination,
        destination_address=DESTINATION,
    ) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        pytest.param({"bundle_digest": "0" * 64}, "another bundle", id="other-bundle"),
        pytest.param({"destination_device": 1}, "not the reviewed", id="other-device"),
        pytest.param(
            {"destination_address": "elsewhere:5432/x"}, "another destination", id="address"
        ),
        pytest.param({"required_reserve_bytes": 0}, "another required reserve", id="reserve"),
        pytest.param(
            {"minimum_free_bytes": 2**62}, "cannot preserve the restored reserve", id="headroom"
        ),
    ],
)
def test_binding_plan_refusals(tmp_path, overrides, message):
    bundle = _bundle(tmp_path, [("s/run.csv", b"x")])
    destination = fresh_destination_root(tmp_path / "restored-root")
    manifest, plan = _binding_plan(bundle, destination, **overrides)

    with pytest.raises(RetainedRestoreError, match=message):
        check_binding_plan(
            plan,
            expected_digest=document_digest(plan),
            manifest=manifest,
            destination_root=destination,
            destination_address=DESTINATION,
        )


def test_binding_plan_digest_must_match_the_reviewed_document(tmp_path):
    bundle = _bundle(tmp_path, [("s/run.csv", b"x")])
    destination = fresh_destination_root(tmp_path / "restored-root")
    manifest, plan = _binding_plan(bundle, destination)

    with pytest.raises(RetainedRestoreError, match="digest does not match"):
        check_binding_plan(
            plan,
            expected_digest="0" * 64,
            manifest=manifest,
            destination_root=destination,
            destination_address=DESTINATION,
        )


def test_destination_measurement_directory_carries_a_template_with_open_choices(tmp_path):
    bundle = _bundle(tmp_path, [("s/run.csv", b"x")])
    destination = fresh_destination_root(tmp_path / "restored-root")

    report = cli.write_destination_measurement(
        read_bundle_manifest(bundle),
        destination_root=destination,
        destination_address=DESTINATION,
        output=tmp_path / "measurement",
    )

    template = json.loads((tmp_path / "measurement" / "binding-template.json").read_text())
    assert (template["minimum_free_bytes"], template["rationale"]) == (None, None)
    assert template["measurement_digest"] == report["measurement_digest"]
    assert report["required_reserve_bytes"] == 400
    with pytest.raises(RetainedRestoreError, match="nothing to bind"):
        cli.write_destination_measurement(
            read_bundle_manifest(_bundle(tmp_path / "none", [], capacity=False)),
            destination_root=destination,
            destination_address=DESTINATION,
            output=tmp_path / "measurement-2",
        )


def test_restore_refuses_an_unreviewed_plan_before_creating_any_database(tmp_path, monkeypatch):
    from app.db.test_database import DatabaseTarget, TestDatabaseConfig

    bundle = _bundle(tmp_path, [("s/run.csv", b"x")])
    destination = tmp_path / "restored-root"
    manifest, plan = _binding_plan(bundle, fresh_destination_root(destination))
    config = TestDatabaseConfig(
        database_url="postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs_restore",
        migration_database_url=(
            "postgresql+psycopg://fermplot:secret@localhost:5532/fermplot_test_fs_restore"
        ),
        target=DatabaseTarget("localhost", 5532, "fermplot_test_fs_restore"),
    )
    monkeypatch.setattr(
        cli, "create_test_database", lambda config: pytest.fail("created a database")
    )

    with pytest.raises(RetainedRestoreError, match="digest does not match"):
        cli.restore_bundle(
            config,
            bundle=bundle,
            destination_root=destination,
            binding=(plan, "0" * 64),
            actor="operator",
            reason="synthetic",
            docker=None,
            window_seconds=600,
        )
    with pytest.raises(RetainedRestoreError, match="retained_restore_deadline"):
        cli.restore_bundle(
            config,
            bundle=bundle,
            destination_root=tmp_path / "other-root",
            binding=(plan, document_digest(plan)),
            actor="operator",
            reason="synthetic",
            docker=None,
            window_seconds=0,
        )


def test_cli_only_restores_into_the_validated_test_database(monkeypatch, tmp_path):
    for name in ("TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "retained_restore",
            "--bundle",
            str(tmp_path),
            "--destination-root",
            str(tmp_path / "root"),
            "--actor",
            "operator",
            "--reason",
            "synthetic",
            "--window-seconds",
            "600",
        ],
    )
    monkeypatch.setattr(cli, "restore_bundle", lambda *args, **kwargs: pytest.fail("restored"))

    with pytest.raises(TestDatabaseSafetyError):
        cli.main()
    assert database_address(OWNER_URL) == "localhost:5532/fermplot_test_fs"
    assert monotonic() > 0


@pytest.mark.parametrize(
    ("module_name", "message"),
    [
        ("retained_restore", "Binding plan exceeds 1 MiB"),
        ("retained_storage", "Plan document exceeds 1 MiB"),
        ("scientific_readiness", "Review document exceeds 4 MiB"),
    ],
)
def test_operator_document_byte_limit_and_utf8(tmp_path, module_name, message):
    from importlib import import_module

    operator = import_module(f"app.db.{module_name}")
    document = tmp_path / "plan.json"
    payload = "é" * (operator.DOCUMENT_BYTE_LIMIT // 2)
    document.write_bytes(payload.encode("utf-8"))
    assert operator._read(document) == payload
    document.write_bytes(payload.encode("utf-8") + b"x")
    with pytest.raises(ValueError) as error:
        operator._read(document)
    assert str(error.value) == message
    document.write_bytes(b"\xff")
    with pytest.raises(UnicodeDecodeError):
        operator._read(document)


def test_operator_output_is_private_and_refuses_existing_destinations(tmp_path):
    from app.db._files import write_private_text

    output = tmp_path / "report.json"
    write_private_text(output, "report\n")
    assert output.read_text() == "report\n"
    assert output.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        write_private_text(output, "replacement")
    assert output.read_text() == "report\n"
    link = tmp_path / "link.json"
    link.symlink_to(output)
    with pytest.raises(FileExistsError):
        write_private_text(link, "replacement")
    assert output.read_text() == "report\n"
