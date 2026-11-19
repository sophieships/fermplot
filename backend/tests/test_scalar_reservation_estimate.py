"""A scalar attempt reserves what its snapshot will write, never less, capped at the limit."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AssayResult,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    Sample,
    ScientificStorageBudget,
    ScientificStorageReservation,
    Unit,
    UploadedFile,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import create_manual_acquisition
from app.services.retained_storage import MAX_RETAINED_BYTES
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.workers import response_control
from app.workers.response_control import RESPONSE_KIND
from tests.response_fixtures import _queued_jobs, claim_response, release_claim, run_claimed
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_response_history import _admit
from tests.test_response_history import history_fixture as history_fixture

pytestmark = pytest.mark.integration

ESCAPED = "\x7f" * 64 + "é" * 32 + "\U0001d6cd" * 16 + '"\\'


def _reserved_and_stored(fixture) -> tuple[int, int]:
    prepared, _guard = prepare(fixture)
    assert "observations" in {chunk.kind for chunk in prepared.chunks}
    with Session(fixture.engine) as db:
        reserved = db.get(ScientificStorageReservation, prepared.context.reservation_id)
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
        run = db.get(Run, fixture.run_id)
        metric = db.get(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get(Unit, metric.default_unit_id)
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="escaped", sample_time_hours=0)
        db.add(sample)
        db.flush()
        for _ in range(8):
            identity = uuid4()
            result = AssayResult(
                id=identity,
                run_id=run.id,
                sample_id=sample.id,
                acquisition_id=create_manual_acquisition(db, run=run, entry_id=identity).id,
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


def test_five_concurrent_small_attempts_fit_one_workspace_allowance(
    responses, monkeypatch, tmp_path
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=5)
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest="a" * 64,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=8 * 1024**3,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest="a" * 64,
            )
        )
        db.commit()
    claims = [
        claim_response(engine, replace(RESPONSE_KIND, slots_per_workspace=5)) for _ in range(5)
    ]
    holding = Barrier(5, timeout=60)
    exclusion = response_control.retained_file_exclusion

    def once_all_have_reserved(*args, **kwargs):
        holding.wait()
        return exclusion(*args, **kwargs)

    monkeypatch.setattr(response_control, "retained_file_exclusion", once_all_have_reserved)
    url = engine.url.render_as_string(hide_password=False)

    def attempt(claim):
        refused = run_claimed(
            claim, database_url=url, storage_root=tmp_path, max_retained_bytes=MAX_RETAINED_BYTES
        )
        if refused is not None:
            holding.abort()
        return refused

    with ThreadPoolExecutor(5) as pool:
        refusals = list(pool.map(attempt, claims))

    assert refusals == [None] * 5
    with Session(engine) as db:
        assert db.scalar(select(ScientificStorageBudget.reserved_bytes)) == 0


def test_an_attempt_whose_estimate_exceeds_the_limit_is_refused_as_before(history_fixture):
    fixture = history_fixture
    _admit(fixture)
    claim = claim_response(fixture.engine)

    refused = run_claimed(
        claim, database_url=fixture.database_url, storage_root=fixture.root, max_retained_bytes=4096
    )
    release_claim(fixture.engine, claim, refused.code)

    assert (refused.code, refused.detail["refusal"]) == (
        "storage_refused",
        "retained_reservation_exhausted",
    )
    with Session(fixture.engine) as db:
        reservation = db.scalar(
            select(ScientificStorageReservation).where(
                ScientificStorageReservation.request_id == claim.job_id
            )
        )
    assert reservation.byte_ceiling == 4096
