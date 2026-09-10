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
    storage.finish_retained_upload(
        None, reservation.id, retained_paths=(file,), storage_root=tmp_path
    )
    assert capacity.reserved_bytes == reservation.remaining_bytes == 0
    assert reservation.state == "published"
    assert file.read_bytes() == b"original source"


def test_finish_rejects_symlinked_source_ancestor_before_accounting(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    outside = tmp_path / "original"
    outside.mkdir()
    (outside / "data.csv").write_bytes(b"source")
    (tmp_path / "source").symlink_to(outside, target_is_directory=True)
    with pytest.raises(storage.RetainedStorageError, match="path_invalid"):
        storage.finish_retained_upload(
            None, uuid4(), retained_paths=(tmp_path / "source" / "data.csv",), storage_root=tmp_path
        )
    db.scalar.assert_not_called()
    assert capacity.reserved_bytes == 200


def test_cleanup_acquires_file_exclusion_before_accounting(monkeypatch, tmp_path):
    calls = []
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200
    )
    db.scalar.side_effect = [capacity, reservation]

    @contextmanager
    def exclusion(*_args):
        calls.append("file")
        yield

    @contextmanager
    def transaction(_bind):
        calls.append("accounting")
        yield db

    monkeypatch.setattr(storage, "retained_file_exclusion", exclusion)
    monkeypatch.setattr(storage, "storage_transaction", transaction)
    storage.abandon_retained_upload(None, reservation.id, cleaned_paths=(), storage_root=tmp_path)
    assert calls == ["file", "accounting"]


def test_cleanup_checks_absolute_and_relative_persisted_upload_paths(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200
    )
    db.scalar.side_effect = [capacity, reservation, uuid4()]
    path = tmp_path / "source" / "data.csv"
    with pytest.raises(storage.RetainedStorageError, match="cleanup_referenced"):
        storage.abandon_retained_upload(
            None, reservation.id, cleaned_paths=(path,), storage_root=tmp_path
        )
    statement = db.scalar.call_args.args[0]
    parameters = statement.compile().params
    assert list(parameters.values())[0] == [str(path), "source/data.csv"]
    assert capacity.reserved_bytes == 200


def test_immutable_chunks_reuse_identical_bytes_and_refuse_corrupt_digest_target(tmp_path):
    import hashlib

    from app.services.retained_input_files import install_retained_chunk

    workspace_id = uuid4()
    payload = b'{"kind":"provenance","schema_version":1}\n'
    with storage.retained_file_exclusion(tmp_path, (tmp_path / ".scientific-inputs",)):
        first = install_retained_chunk(tmp_path, workspace_id, payload, checkpoint=lambda: None)
        second = install_retained_chunk(tmp_path, workspace_id, payload, checkpoint=lambda: None)
        assert first == second
        assert first.sha256 == hashlib.sha256(payload).hexdigest()
        path = tmp_path / first.storage_key
        assert path.read_bytes() == payload
        assert path.stat().st_mode & 0o777 == 0o600
        path.write_bytes(b"corrupt")
        with pytest.raises(storage.RetainedStorageError, match="digest_mismatch"):
            install_retained_chunk(tmp_path, workspace_id, payload, checkpoint=lambda: None)
        assert path.read_bytes() == b"corrupt"
    assert not list(tmp_path.rglob(".pending-*"))


def test_chunk_cancellation_removes_only_its_private_unfinished_file(tmp_path):
    from app.services.retained_input_files import install_retained_chunk

    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic attempt cancelled")

    with storage.retained_file_exclusion(tmp_path, (tmp_path / ".scientific-inputs",)):
        with pytest.raises(RuntimeError, match="cancelled"):
            install_retained_chunk(tmp_path, uuid4(), b"x" * 131072, checkpoint=cancelled)
    assert not [path for path in (tmp_path / ".scientific-inputs").rglob("*") if path.is_file()]


def test_finish_checks_aggregate_artifacts_and_keeps_charge_when_one_is_missing(
    monkeypatch, tmp_path
):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200, byte_ceiling=200
    )
    paths = (tmp_path / "data.csv", tmp_path / "truth.json", tmp_path / ".fermplot-source.json")
    paths[0].write_bytes(b"x" * 100)
    paths[1].write_bytes(b"y" * 100)
    with pytest.raises(FileNotFoundError):
        storage.finish_retained_upload(
            None, reservation.id, retained_paths=paths, storage_root=tmp_path
        )
    db.scalar.assert_not_called()
    paths[2].write_bytes(b"marker")
    db.scalar.side_effect = [capacity, reservation]
    with pytest.raises(storage.RetainedStorageError, match="reservation_exceeded"):
        storage.finish_retained_upload(
            None, reservation.id, retained_paths=paths, storage_root=tmp_path
        )
    assert capacity.reserved_bytes == reservation.remaining_bytes == 200
    paths[0].write_bytes(b"x")
    db.scalar.side_effect = [capacity, reservation]
    storage.finish_retained_upload(
        None, reservation.id, retained_paths=paths, storage_root=tmp_path
    )
    assert capacity.reserved_bytes == reservation.remaining_bytes == 0
    assert all(path.exists() for path in paths)


def test_cleanup_checks_synthetic_truth_reference_in_both_path_forms(monkeypatch, tmp_path):
    db, capacity = accounting(monkeypatch, tmp_path, reserved=200)
    reservation = ScientificStorageReservation(
        id=uuid4(), purpose="upload", state="active", remaining_bytes=200
    )
    db.scalar.side_effect = [capacity, reservation, uuid4()]
    path = tmp_path / "source" / "truth.json"
    with pytest.raises(storage.RetainedStorageError, match="cleanup_referenced"):
        storage.abandon_retained_upload(
            None, reservation.id, cleaned_paths=(path,), storage_root=tmp_path
        )
    compiled = db.scalar.call_args.args[0].compile()
    assert "synthetic_truth_path" in compiled.params.values()
    assert list(compiled.params.values()).count([str(path), "source/truth.json"]) == 2
    assert capacity.reserved_bytes == 200


def test_descriptor_exhaustion_refuses_publication_and_releases_acquired_locks(
    monkeypatch, tmp_path
):
    import errno

    original_open = storage.os.open
    calls = 0

    def exhausted(path, flags, mode=0o600):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError(errno.EMFILE, "synthetic descriptor exhaustion")
        return original_open(path, flags, mode)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "open", exhausted)
        with pytest.raises(storage.RetainedStorageError, match="descriptor_capacity"):
            with storage.retained_file_exclusion(
                tmp_path, (tmp_path / "source-a", tmp_path / "source-b")
            ):
                pytest.fail("file descriptor exhaustion must refuse publication")
    with storage.retained_file_exclusion(tmp_path, whole_volume=True):
        pass
