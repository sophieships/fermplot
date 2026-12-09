"""Retained chunks are stored zlib-compressed as format 2, and format 1 chunks still replay."""

import os
import tracemalloc
import zlib
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    ScientificBlob,
    ScientificManifestChunk,
    ScientificStorageBudget,
    ScientificStorageReservation,
)
from app.services import retained_input_files
from app.services.retained_input_files import (
    MAX_CHUNK_BYTES,
    MAX_CHUNKS,
    encode_chunk,
    install_retained_chunk,
    read_retained_chunk,
    stored_bound,
    verify_retained_file,
)
from app.services.retained_storage import RetainedStorageError
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_scalar


def _unchecked():
    return None


def _formats(fixture, manifest_id) -> set[int]:
    with Session(fixture.engine) as db:
        return set(
            db.scalars(
                select(ScientificBlob.format_version)
                .join(ScientificManifestChunk, ScientificManifestChunk.blob_id == ScientificBlob.id)
                .where(ScientificManifestChunk.manifest_id == manifest_id)
            )
        )


def _replayed(fixture, published):
    return replay_retained_scalar(
        fixture.engine,
        fixture.actor,
        published.execution_id,
        storage_root=fixture.root,
        checkpoint=_unchecked,
    )


def _verified(fixture, prepared) -> None:
    for chunk in prepared.chunks:
        proof = verify_retained_file(
            fixture.root, chunk.storage_key, chunk.sha256, checkpoint=_unchecked
        )
        assert proof.byte_length == chunk.byte_length


@pytest.mark.integration
def test_a_compressed_attempt_publishes_verifies_and_replays(scalar_fixture):
    fixture = scalar_fixture
    prepared, guard = prepare(fixture)
    published = publish(fixture, prepared, guard)

    assert _formats(fixture, published.manifest_id) == {2}
    _verified(fixture, prepared)
    for chunk in prepared.chunks:
        records = read_retained_chunk(
            fixture.root, chunk.storage_key, chunk.sha256, 2, checkpoint=_unchecked
        )
        assert zlib.decompress((fixture.root / chunk.storage_key).read_bytes()) == records
        assert chunk.byte_length < len(records)
    assert _replayed(fixture, published) == prepared.context.result


@pytest.mark.integration
def test_a_version_1_attempt_replays_to_its_compressed_twin(scalar_fixture, monkeypatch):
    fixture = scalar_fixture
    with monkeypatch.context() as patch:
        patch.setattr(retained_input_files, "encode_chunk", lambda records: (1, records))
        stored, stored_guard = prepare(fixture)
        uncompressed = publish(fixture, stored, stored_guard)
    prepared, guard = prepare(fixture)
    compressed = publish(fixture, prepared, guard)

    assert _formats(fixture, uncompressed.manifest_id) == {1}
    assert _formats(fixture, compressed.manifest_id) == {2}
    _verified(fixture, stored)
    _verified(fixture, prepared)
    assert sum(chunk.byte_length for chunk in prepared.chunks) < sum(
        chunk.byte_length for chunk in stored.chunks
    )
    assert _replayed(fixture, uncompressed) == _replayed(fixture, compressed)
    assert _replayed(fixture, compressed) == prepared.context.result


@pytest.mark.integration
def test_accounting_charges_the_compressed_bytes(scalar_fixture):
    fixture = scalar_fixture
    workspace_id = fixture.actor.active_workspace.id
    with Session(fixture.engine) as db:
        accounted = db.get_one(ScientificStorageBudget, workspace_id).accounted_bytes

    prepared, _guard = prepare(fixture)

    stored = sum(chunk.byte_length for chunk in prepared.chunks)
    records = sum(
        len(
            read_retained_chunk(
                fixture.root, chunk.storage_key, chunk.sha256, 2, checkpoint=_unchecked
            )
        )
        for chunk in prepared.chunks
    )
    on_disk = sum((fixture.root / chunk.storage_key).stat().st_size for chunk in prepared.chunks)
    with Session(fixture.engine) as db:
        reservation = db.get_one(ScientificStorageReservation, prepared.context.reservation_id)
        charged = db.scalar(
            select(func.sum(ScientificBlob.byte_length)).where(
                ScientificBlob.creating_reservation_id == reservation.id
            )
        )
        budget = db.get_one(ScientificStorageBudget, workspace_id)
        assert stored == on_disk == charged < records
        assert reservation.byte_ceiling - reservation.remaining_bytes == stored
        assert budget.accounted_bytes - accounted == stored


@pytest.mark.parametrize("inflated", [MAX_CHUNK_BYTES + 1, 64 * MAX_CHUNK_BYTES])
def test_a_chunk_that_inflates_past_4_mib_is_refused_without_inflating_it(tmp_path, inflated):
    block = b"\n" * MAX_CHUNK_BYTES
    encoder = zlib.compressobj(9)
    whole, rest = divmod(inflated, MAX_CHUNK_BYTES)
    bomb = b"".join(encoder.compress(block) for _ in range(whole))
    bomb += encoder.compress(block[:rest]) + encoder.flush()
    proof = install_retained_chunk(tmp_path, uuid4(), bomb, checkpoint=_unchecked)

    tracemalloc.start()
    try:
        with pytest.raises(RetainedStorageError, match="^retained_chunk_size$"):
            read_retained_chunk(tmp_path, proof.storage_key, proof.sha256, 2, checkpoint=_unchecked)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4 * MAX_CHUNK_BYTES


def test_a_chunk_of_exactly_4_mib_of_records_reads(tmp_path):
    records = b"{}\n" * (MAX_CHUNK_BYTES // 3) + b"\n"
    version, stored = encode_chunk(records)
    proof = install_retained_chunk(tmp_path, uuid4(), stored, checkpoint=_unchecked)

    read = read_retained_chunk(
        tmp_path, proof.storage_key, proof.sha256, version, checkpoint=_unchecked
    )

    assert len(read) == MAX_CHUNK_BYTES and read == records


@pytest.mark.parametrize(
    "sizes",
    [[1] * MAX_CHUNKS, [MAX_CHUNK_BYTES] * 2, [MAX_CHUNK_BYTES // 3, 17, 65_537]],
    ids=["most-chunks", "largest-chunks", "mixed"],
)
def test_incompressible_records_store_within_what_their_attempt_reserves(sizes):
    stored = sum(len(encode_chunk(os.urandom(size))[1]) for size in sizes)

    assert sum(sizes) < stored <= stored_bound(sum(sizes))


@pytest.mark.integration
def test_postgresql_refuses_an_unrecognized_retained_chunk_format(scalar_fixture, monkeypatch):
    monkeypatch.setattr(retained_input_files, "encode_chunk", lambda records: (3, b"3" + records))
    with pytest.raises(IntegrityError, match="chk_scientific_blob_size"):
        prepare(scalar_fixture)
