"""Retained assay results keep the source file they were imported from."""

import hashlib
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import DataSource, MeasurementType, Run, Unit, UploadedFile
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import ensure_source_segment
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def _imported_assay(db, fixture):
    run = db.get_one(Run, fixture.run_id)
    metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
    source = DataSource(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        source_kind="assay",
        source_type="csv_upload",
    )
    path = fixture.root / str(source.id) / "assays.csv"
    path.parent.mkdir()
    path.write_bytes(b"sample_code,glucose\nimported,7\n")
    uploaded = UploadedFile(
        id=uuid4(),
        workspace_id=run.workspace_id,
        filename=path.name,
        file_path=f"{source.id}/{path.name}",
        file_size=path.stat().st_size,
    )
    db.add(uploaded)
    db.flush()
    source.uploaded_file_id = uploaded.id
    source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    db.add(source)
    db.flush()
    segment = ensure_source_segment(
        db,
        source,
        channel_key="assay_results",
        channel_kind="assay_results",
        coordinate_frame="sample_collection",
    )
    create_assay_result(
        db,
        workspace_id=run.workspace_id,
        sample=create_sample(
            db,
            run_id=run.id,
            run_origin=run.origin_ts_utc,
            sample_code="imported",
            sample_time_hours=1,
        ),
        metric=metric,
        unit=db.get(Unit, metric.default_unit_id),
        resolver=load_unit_resolver(db),
        catalogue_fingerprint=unit_evidence_fingerprints(db)[str(metric.id)],
        value_numeric=7,
        data_source_id=source.id,
        acquisition_source_segment=segment,
    )
    bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return source.id, path


def test_an_imported_assay_pins_its_source_file_and_is_withheld_once_the_file_is_gone(
    scalar_fixture,
):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        source_id, path = _imported_assay(db, fixture)
        db.commit()
    fixture.spec = ScientificSpecV1.model_validate(
        fixture.spec.model_dump(mode="json")
        | {
            "input": {
                "metric_id": str(fixture.spec.input.metric_id),
                "source_kind": "assay_results",
            },
            "calculation": {"method": "last:v1"},
        }
    )

    pinned, _guard = prepare(fixture)
    path.unlink()
    withheld, _guard = prepare(fixture)

    assert pinned.context.result.value == 7
    assert [(item.data_source_id, item.role) for item in pinned.sources] == [
        (source_id, "original_upload")
    ]
    assert withheld.context.result.value is None
    assert withheld.context.resolver_exclusions == {"retained_source_unavailable": 1}
