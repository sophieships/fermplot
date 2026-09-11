"""Measured storage admission and publication/writer exclusion contracts."""

from uuid import uuid4

import pytest

from app.services import retained_storage as storage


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
