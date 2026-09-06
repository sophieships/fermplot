"""Measured storage admission and publication/writer exclusion contracts."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.models.domain import RetainedStorageCapacity, ScientificStorageReservation
from app.services import retained_storage as storage


def accounting(monkeypatch, tmp_path, *, reserved=0, minimum=100, free=1000):
    capacity = RetainedStorageCapacity(
        id=1,
        volume_device=tmp_path.stat().st_dev,
        minimum_free_bytes=minimum,
        reserved_bytes=reserved,
        measurement_digest="a" * 64,
    )
    db = MagicMock()
    db.scalar.side_effect = [capacity, None]

    @contextmanager
    def transaction(_bind):
        yield db

    monkeypatch.setattr(storage, "storage_transaction", transaction)
    monkeypatch.setattr(storage.os, "statvfs", lambda _: SimpleNamespace(f_bavail=free, f_frsize=1))
    return db, capacity


def test_volume_floor_includes_other_unwritten_reservations(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=700)
    with pytest.raises(storage.RetainedStorageError, match="retained_capacity_exhausted"):
        storage.reserve_retained_upload(
            None, workspace_id=uuid4(), request_id=uuid4(), max_bytes=201, storage_root=tmp_path
        )
    assert capacity.reserved_bytes == 700
    db.add.assert_not_called()
    db.scalar.side_effect = [capacity, None]
    reservation_id = storage.reserve_retained_upload(
        None, workspace_id=uuid4(), request_id=uuid4(), max_bytes=200, storage_root=tmp_path
    )
    assert capacity.reserved_bytes == 900
    assert db.add.call_args.args[0].id == reservation_id


def test_duplicate_admission_cannot_share_one_writers_reservation(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path)
    db.scalar.side_effect = [capacity, ScientificStorageReservation(id=uuid4())]
    with pytest.raises(storage.RetainedStorageError, match="already_used"):
        storage.reserve_retained_upload(
            None, workspace_id=uuid4(), request_id=uuid4(), max_bytes=200, storage_root=tmp_path
        )
    assert capacity.reserved_bytes == 0


def test_unconfigured_legacy_upload_only_when_responses_disabled(monkeypatch, tmp_path):
    db, _ = accounting(monkeypatch, tmp_path)
    monkeypatch.setattr(storage, "configured_capabilities", lambda: {"responses": False})
    db.scalar.side_effect = [None]
    assert (
        storage.reserve_retained_upload(
            None, workspace_id=uuid4(), request_id=uuid4(), max_bytes=200, storage_root=tmp_path
        )
        is None
    )
    monkeypatch.setattr(storage, "configured_capabilities", lambda: {"responses": True})
    db.scalar.side_effect = [None]
    with pytest.raises(storage.RetainedStorageError, match="unconfigured"):
        storage.reserve_retained_upload(
            None, workspace_id=uuid4(), request_id=uuid4(), max_bytes=200, storage_root=tmp_path
        )


def test_unknown_or_incomplete_cleanup_keeps_reservation(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200
    )
    storage.abandon_retained_upload(None, reservation.id, storage_root=tmp_path)
    db.scalar.assert_not_called()
    file = tmp_path / "source" / "data.csv"
    file.parent.mkdir()
    file.write_bytes(b"retained")
    db.scalar.side_effect = [capacity, reservation]
    with pytest.raises(storage.RetainedStorageError, match="cleanup_incomplete"):
        storage.abandon_retained_upload(
            None, reservation.id, cleaned_paths=(file,), storage_root=tmp_path
        )
    assert capacity.reserved_bytes == reservation.remaining_bytes == 200
    file.unlink()
    db.scalar.side_effect = [capacity, reservation, uuid4()]
    with pytest.raises(storage.RetainedStorageError, match="cleanup_referenced"):
        storage.abandon_retained_upload(
            None, reservation.id, cleaned_paths=(file,), storage_root=tmp_path
        )
    assert capacity.reserved_bytes == 200
    db.scalar.side_effect = [capacity, reservation, None]
    storage.abandon_retained_upload(
        None, reservation.id, cleaned_paths=(file,), storage_root=tmp_path
    )
    assert capacity.reserved_bytes == reservation.remaining_bytes == 0
    assert reservation.state == "abandoned"


def test_source_directory_and_volume_resets_exclude_publication(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "LOCK_WAIT_SECONDS", 0.015)
    source = tmp_path / "source"
    with storage.retained_file_exclusion(tmp_path, (source / "data.csv",)):
        with pytest.raises(storage.RetainedStorageError, match="busy"):
            with storage.retained_file_exclusion(tmp_path, (source,)):
                pytest.fail("source parent deletion must wait for publication")
        with pytest.raises(storage.RetainedStorageError, match="busy"):
            with storage.retained_file_exclusion(tmp_path, whole_volume=True):
                pytest.fail("whole volume reset must wait for publication")
        with storage.retained_file_exclusion(tmp_path, (tmp_path / "another" / "data.csv",)):
            pass


def test_exclusion_rejects_symlinks_and_parent_traversal(tmp_path):
    (tmp_path / "linked").symlink_to(tmp_path / "elsewhere")
    for path in (tmp_path / "linked" / "data.csv", tmp_path / ".." / "outside"):
        with pytest.raises(storage.RetainedStorageError, match="path_invalid"):
            with storage.retained_file_exclusion(tmp_path, (path,)):
                pytest.fail("unsafe source path accepted")


def test_finish_fsyncs_bytes_and_releases_only_after_known_durability(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200, byte_ceiling=200
    )
    file = tmp_path / "data.csv"
    file.write_bytes(b"original source")
    db.scalar.side_effect = [capacity, reservation]
    storage.finish_retained_upload(None, reservation.id, retained_path=file)
    assert capacity.reserved_bytes == reservation.remaining_bytes == 0
    assert reservation.state == "published"
    assert file.read_bytes() == b"original source"
