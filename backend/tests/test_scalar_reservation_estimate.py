"""A scalar attempt reserves what its snapshot will write, never less, capped at the limit."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AssayResult,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    Run,
    Sample,
    ScientificBlob,
    ScientificStorageBudget,
    ScientificStorageReservation,
    Unit,
    UploadedFile,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.retained_reservation import ScalarReservation
from app.services.retained_storage import MAX_RETAINED_BYTES
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from tests.response_fixtures import claim_response, release_claim, run_claimed
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_read_fixtures import legacy_manual_acquisition
from tests.test_response_history import _admit
from tests.test_response_history import history_fixture as history_fixture

pytestmark = pytest.mark.integration

ESCAPED = "\x7f" * 64 + "é" * 32 + "\U0001d6cd" * 16 + '"\\'


def _reserved_and_stored(fixture) -> tuple[int, int]:
    prepared, _guard = prepare(fixture)
    assert "observations" in {chunk.kind for chunk in prepared.chunks}
    with Session(fixture.engine) as db:
        reserved = db.get_one(ScientificStorageReservation, prepared.context.reservation_id)
    return reserved.byte_ceiling, sum(chunk.byte_length for chunk in prepared.chunks)


def test_a_channel_attempt_reserves_no_less_than_its_chunks_store(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        db.execute(
            update(MeasurementChannel)
            .where(MeasurementChannel.run_id == fixture.run_id)
            .values(column_name=ESCAPED, unit_evidence={"note": ESCAPED})
        )
        db.execute(
            update(DataSource)
            .where(DataSource.run_id == fixture.run_id)
            .values(source_name=ESCAPED)
        )
        uploads = select(DataSource.uploaded_file_id).where(DataSource.run_id == fixture.run_id)
        db.execute(
            update(UploadedFile)
            .where(UploadedFile.id.in_(uploads))
            .values(upload_metadata={"note": ESCAPED})
        )
        db.commit()

    reserved, stored = _reserved_and_stored(fixture)

    assert stored <= reserved < 8 * 1024**2


def test_an_assay_attempt_reserves_no_less_than_its_chunks_store(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get_one(Unit, metric.default_unit_id)
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="escaped", sample_time_hours=0)
        db.add(sample)
        db.flush()
        for _ in range(8):
            identity = uuid4()
            result = AssayResult(
                id=identity,
                run_id=run.id,
                sample_id=sample.id,
                acquisition_id=legacy_manual_acquisition(db, run=run, entry_id=identity).id,
                observation_origin={"kind": "manual_entry", "entry_id": str(identity)},
                measurement_type_id=metric.id,
                measurement_type_version=metric.current_version,
                unit_id=unit.id,
                value_text=ESCAPED,
                method="censored",
                quality="good",
            )
            record_assay_unit_evidence(
                result,
                metric,
                unit,
                unit,
                catalogue_fingerprint=unit_evidence_fingerprints(db)[str(metric.id)],
            )
            db.add(result)
        db.commit()
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
        "assay_method": "censored",
    }
    fixture.spec = ScientificSpecV1.model_validate(payload)

    reserved, stored = _reserved_and_stored(fixture)

    assert stored <= reserved < 8 * 1024**2


def test_five_concurrent_small_attempts_fit_one_workspace_allowance(scalar_fixture):
    fixture = scalar_fixture
    attempts = [prepare(fixture, limit_bytes=MAX_RETAINED_BYTES) for _ in range(5)]
    states = select(ScientificStorageReservation.state).where(
        ScientificStorageReservation.workspace_id == DEVELOPMENT_SANDBOX_ID
    )
    with Session(fixture.engine) as db:
        assert db.scalars(states).all() == ["active"] * 5

    for prepared, guard in attempts:
        publish(fixture, prepared, guard)

    with Session(fixture.engine) as db:
        assert db.scalars(states).all() == ["published"] * 5
        assert db.get_one(ScientificStorageBudget, DEVELOPMENT_SANDBOX_ID).reserved_bytes == 0


def _run(fixture, limit_bytes=8 * 1024**2):
    _admit(fixture)
    claim = claim_response(fixture.engine)
    refused = run_claimed(
        claim,
        database_url=fixture.database_url,
        storage_root=fixture.root,
        max_retained_bytes=limit_bytes,
    )
    if refused is not None:
        release_claim(fixture.engine, claim, refused.code)
    with Session(fixture.engine) as db:
        reservation = db.scalar(
            select(ScientificStorageReservation).where(
                ScientificStorageReservation.request_id == claim.job_id
            )
        )
        stored = db.scalar(select(func.coalesce(func.sum(ScientificBlob.byte_length), 0)))
    return refused, reservation, stored


def test_an_attempt_whose_chunks_exceed_the_limit_is_refused_as_before(history_fixture):
    refused, reservation, _stored = _run(history_fixture, limit_bytes=512)

    assert (refused.code, refused.detail["refusal"]) == (
        "storage_refused",
        "retained_reservation_exhausted",
    )
    assert reservation.byte_ceiling == 512


def test_an_estimate_one_byte_over_the_limit_reserves_the_limit_and_publishes(
    history_fixture, monkeypatch
):
    estimates = []
    reserve = ScalarReservation.reserve

    def limit_one_byte_short(self, bind, actor, estimated_bytes, *, storage_root):
        estimates.append(estimated_bytes)
        self.limit_bytes = estimated_bytes - 1
        return reserve(self, bind, actor, estimated_bytes, storage_root=storage_root)

    monkeypatch.setattr(ScalarReservation, "reserve", limit_one_byte_short)

    refused, reservation, stored = _run(history_fixture)

    assert refused is None
    assert (reservation.state, reservation.byte_ceiling) == ("published", estimates[0] - 1)
    assert 0 < stored < reservation.byte_ceiling


def test_a_limit_above_two_gib_fails_even_a_small_attempt_before_it_reserves(history_fixture):
    refused, reservation, stored = _run(history_fixture, limit_bytes=MAX_RETAINED_BYTES + 1)

    assert refused.code == "internal_error"
    assert (reservation, stored) == (None, 0)
