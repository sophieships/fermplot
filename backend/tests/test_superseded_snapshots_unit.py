"""Unit tests for superseded generation snapshot serialization, verification, and safety."""

from __future__ import annotations

import gzip
import json
import random
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.digests import sha256_hex
from app.models.domain import MeasurementChannel
from app.services.superseded_snapshots import (
    SUPERSEDED_SNAPSHOT_FORMAT,
    SupersededSnapshotChecksumMismatch,
    SupersededSnapshotMissingError,
    iter_verified_superseded_snapshot_bytes,
    read_superseded_snapshot_records,
    resolve_superseded_snapshot_path,
    superseded_snapshot_storage_key,
    verify_superseded_snapshot_file,
    write_channel_snapshot_file,
)


def _sample_channel(
    *,
    workspace_id,
    run_id,
    data_source_id,
    job_id,
    points: int = 3,
    values: list[float] | None = None,
) -> MeasurementChannel:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    vals = values if values is not None else [1.25, float("nan"), 3.75][:points]
    return MeasurementChannel(
        id=uuid4(),
        workspace_id=workspace_id,
        run_id=run_id,
        data_source_id=data_source_id,
        ingestion_job_id=job_id,
        acquisition_id=uuid4(),
        acquisition_source_segment_id=uuid4(),
        chunk_no=0,
        column_name="Glucose (g/L)",
        measurement_type_id=uuid4(),
        measurement_type_version=2,
        variable_name="glucose",
        variable_display_name="Glucose",
        unit_symbol="g/L",
        unit_id=uuid4(),
        source_unit_id=uuid4(),
        unit_resolution="resolved",
        unit_evidence={"schema_version": 1, "unit_origin": "header"},
        unit_review={
            "schema_version": 2,
            "groups": [{"rows": [[0, points - 1]], "manifest_digests": ["a" * 64]}],
        },
        metric_mapping_id=uuid4(),
        time_source="timestamp",
        timezone="UTC",
        time_hours=[float(i) for i in range(points)],
        value=vals,
        source_value=[10.0 * (i + 1) for i in range(points)],
        row_index=list(range(points)),
        ts_utc=[now for _ in range(points)],
        quality=[0, 1, 0][:points] if points == 3 else None,
        value_condition=[0, 2, 0][:points] if points == 3 else None,
        flag_detail={"1": [{"code": "non_finite"}]} if points == 3 else None,
        point_count=points,
        first_time_hours=0.0,
        last_time_hours=float(points - 1),
        min_value=1.25,
        max_value=3.75,
        last_value=3.75,
        created_at=now,
    )


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "/etc/passwd",
        "../escape.jsonl.gz",
        "superseded_generations",
        "superseded_generations/../../etc/passwd",
        "uploads/not-superseded.jsonl.gz",
        "superseded_generations/ws\\job.jsonl.gz",
        "superseded_generations/ws/job\x00.jsonl.gz",
    ],
)
def test_resolve_superseded_snapshot_path_rejects_traversal(tmp_path, bad_key):
    with pytest.raises(ValueError, match="superseded"):
        resolve_superseded_snapshot_path(bad_key, storage_root=tmp_path)


def test_snapshot_round_trip_is_deterministic_with_mtime_zero(tmp_path):
    ws_id, run_id, ds_id, job_id = uuid4(), uuid4(), uuid4(), uuid4()
    channel = _sample_channel(
        workspace_id=ws_id, run_id=run_id, data_source_id=ds_id, job_id=job_id
    )

    meta1, path1 = write_channel_snapshot_file(
        workspace_id=ws_id,
        job_id=job_id,
        channels=[channel],
        parser_version="fermplot_csv_v3",
        source_profile_revision=4,
        storage_root=tmp_path,
    )
    raw1 = path1.read_bytes()

    meta2, path2 = write_channel_snapshot_file(
        workspace_id=ws_id,
        job_id=job_id,
        channels=[channel],
        parser_version="fermplot_csv_v3",
        source_profile_revision=4,
        storage_root=tmp_path,
    )
    raw2 = path2.read_bytes()

    assert path1 == path2
    assert raw1 == raw2
    assert raw1[4:8] == b"\x00\x00\x00\x00"  # gzip header mtime == 0
    assert meta1 == meta2
    assert meta1.format == SUPERSEDED_SNAPSHOT_FORMAT
    assert meta1.storage_key == superseded_snapshot_storage_key(ws_id, job_id)
    assert meta1.sha256 == sha256_hex(raw1)
    assert meta1.byte_size == len(raw1)
    assert meta1.row_count == 3
    assert meta1.channel_count == 1
    assert meta1.parser_version == "fermplot_csv_v3"
    assert meta1.source_profile_revision == 4

    records = list(
        read_superseded_snapshot_records(
            meta1.storage_key,
            expected_sha256=meta1.sha256,
            expected_bytes=meta1.byte_size,
            storage_root=tmp_path,
        )
    )
    assert len(records) == 1
    rec = records[0]
    assert rec["column_name"] == "Glucose (g/L)"
    assert rec["unit_evidence"] == {"schema_version": 1, "unit_origin": "header"}
    assert rec["unit_review"] == channel.unit_review
    assert rec["flag_detail"] == {"1": [{"code": "non_finite"}]}
    assert rec["time_hours"] == [0.0, 1.0, 2.0]
    assert rec["value"] == [1.25, None, 3.75]
    assert rec["source_value"] == [10.0, 20.0, 30.0]
    assert rec["row_index"] == [0, 1, 2]
    assert rec["quality"] == [0, 1, 0]
    assert rec["value_condition"] == [0, 2, 0]
    assert rec["point_count"] == 3


def test_snapshot_exceeding_4_mib_streams_cleanly_without_blob_cap(tmp_path):
    """Prove snapshots over 4 MiB compressed write and verify with zero scientific_blobs cap."""
    ws_id, run_id, ds_id, job_id = uuid4(), uuid4(), uuid4(), uuid4()
    rng = random.Random(42)
    # 550k high-entropy floats compress to > 4 MiB in a single columnar channel JSONL line.
    points = 550_000
    values = [rng.random() for _ in range(points)]
    channel = _sample_channel(
        workspace_id=ws_id,
        run_id=run_id,
        data_source_id=ds_id,
        job_id=job_id,
        points=points,
        values=values,
    )

    meta, path = write_channel_snapshot_file(
        workspace_id=ws_id,
        job_id=job_id,
        channels=[channel],
        parser_version="fermplot_csv_v3",
        storage_root=tmp_path,
    )
    assert meta.byte_size > 4 * 1024 * 1024
    assert path.stat().st_size == meta.byte_size
    assert meta.row_count == points
    assert meta.channel_count == 1

    verified = verify_superseded_snapshot_file(
        meta.storage_key,
        expected_sha256=meta.sha256,
        expected_bytes=meta.byte_size,
        storage_root=tmp_path,
    )
    assert verified == path

    streamed_total = sum(
        len(chunk)
        for chunk in iter_verified_superseded_snapshot_bytes(
            meta.storage_key,
            expected_sha256=meta.sha256,
            expected_bytes=meta.byte_size,
            storage_root=tmp_path,
        )
    )
    assert streamed_total == meta.byte_size

    with gzip.open(path, "rt", encoding="utf-8") as stream:
        lines = [line for line in stream if line.strip()]
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["point_count"] == points
    assert parsed["value"][0] == values[0]
    assert parsed["value"][-1] == values[-1]


def test_snapshot_verification_refuses_tampering_and_missing_files(tmp_path):
    ws_id, run_id, ds_id, job_id = uuid4(), uuid4(), uuid4(), uuid4()
    channel = _sample_channel(
        workspace_id=ws_id, run_id=run_id, data_source_id=ds_id, job_id=job_id
    )
    meta, path = write_channel_snapshot_file(
        workspace_id=ws_id,
        job_id=job_id,
        channels=[channel],
        storage_root=tmp_path,
    )

    # Corrupt one byte while preserving length.
    corrupted = bytearray(path.read_bytes())
    corrupted[-1] ^= 0xFF
    path.write_bytes(bytes(corrupted))
    with pytest.raises(SupersededSnapshotChecksumMismatch):
        verify_superseded_snapshot_file(
            meta.storage_key,
            expected_sha256=meta.sha256,
            expected_bytes=meta.byte_size,
            storage_root=tmp_path,
        )

    path.unlink()
    with pytest.raises(SupersededSnapshotMissingError):
        verify_superseded_snapshot_file(
            meta.storage_key,
            expected_sha256=meta.sha256,
            expected_bytes=meta.byte_size,
            storage_root=tmp_path,
        )


def test_snapshot_verification_rejects_mismatched_workspace_or_job_key(tmp_path):
    ws_id, other_ws_id, run_id, ds_id, job_id, other_job_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    channel = _sample_channel(
        workspace_id=ws_id, run_id=run_id, data_source_id=ds_id, job_id=job_id
    )
    meta, _ = write_channel_snapshot_file(
        workspace_id=ws_id,
        job_id=job_id,
        channels=[channel],
        storage_root=tmp_path,
    )
    with pytest.raises(SupersededSnapshotChecksumMismatch):
        verify_superseded_snapshot_file(
            meta.storage_key,
            expected_sha256=meta.sha256,
            expected_bytes=meta.byte_size,
            expected_workspace_id=other_ws_id,
            expected_job_id=job_id,
            storage_root=tmp_path,
        )
    with pytest.raises(SupersededSnapshotChecksumMismatch):
        verify_superseded_snapshot_file(
            meta.storage_key,
            expected_sha256=meta.sha256,
            expected_bytes=meta.byte_size,
            expected_workspace_id=ws_id,
            expected_job_id=other_job_id,
            storage_root=tmp_path,
        )


def test_pending_snapshot_unlinked_on_implicit_session_close(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.services.superseded_snapshots import _register_rollback_cleanup

    engine = create_engine("sqlite:///:memory:")
    pending_file = tmp_path / "orphan.jsonl.gz"
    pending_file.write_bytes(b"payload")
    session = Session(engine)
    session.begin()
    _register_rollback_cleanup(session, pending_file)
    assert pending_file.exists()
    session.close()
    assert not pending_file.exists()


def test_rollback_cleanup_preserves_replaced_snapshot_inode(tmp_path):
    import os

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.services.superseded_snapshots import _register_rollback_cleanup

    engine = create_engine("sqlite:///:memory:")
    target = tmp_path / "canonical.jsonl.gz"
    target.write_bytes(b"first-attempt")

    session = Session(engine)
    session.begin()
    _register_rollback_cleanup(session, target)

    # Simulate a winning retry atomically replacing the same canonical path with a new inode.
    replacement = tmp_path / "replacement.tmp"
    replacement.write_bytes(b"winning-attempt")
    os.replace(replacement, target)

    session.rollback()
    assert target.is_file()
    assert target.read_bytes() == b"winning-attempt"
    session.close()
