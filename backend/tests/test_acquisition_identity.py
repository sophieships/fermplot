"""Recorded streams preserve independent observations and database-enforced lineage."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    Acquisition,
    AssayResult,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
    Sample,
    Workspace,
)
from app.services.acquisitions import ensure_source_segment, source_cell_origin
from app.services.sample_writes import create_assay_result
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import UnitResolver

pytestmark = pytest.mark.integration


@pytest.fixture
def observations(guarded_database):
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        workspace = Workspace(id=uuid4(), slug=str(uuid4()), name="Acquisition workspace")
        foreign = Workspace(id=uuid4(), slug=str(uuid4()), name="Foreign workspace")
        db.add_all([workspace, foreign])
        db.flush()
        run = Run(id=uuid4(), workspace_id=workspace.id, name="Probe run")
        other_run = Run(id=uuid4(), workspace_id=foreign.id, name="Other run")
        metric = MeasurementType(id=uuid4(), code=str(uuid4()), name="Probe")
        db.add_all([run, other_run, metric])
        db.flush()
        sources = [
            DataSource(
                id=uuid4(),
                workspace_id=run.workspace_id,
                run_id=run.id,
                source_kind="timeseries",
                source_type="csv_upload",
            )
            for _ in range(3)
        ]
        db.add_all(sources)
        db.flush()
        segments = [
            ensure_source_segment(
                db,
                source,
                channel_key="Probe",
                channel_kind="parser_column",
                coordinate_frame="source_relative",
            )
            for source in sources[:2]
        ]
        jobs, raw_rows, normalized_rows, curated_rows = [], [], [], []
        for source, segment in zip(sources[:2], segments, strict=True):
            job = IngestionJob(
                id=uuid4(),
                data_source_id=source.id,
                status="completed",
                completed_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.flush()
            raw = MeasurementRaw(
                id=uuid4(),
                job_id=job.id,
                data_source_id=source.id,
                acquisition_id=segment.acquisition_id,
                acquisition_source_segment_id=segment.id,
                row_index=0,
                column_name="Probe",
                time_hours=0,
                value_numeric=1,
            )
            db.add(raw)
            db.flush()
            normalized = MeasurementNormalized(
                id=uuid4(),
                raw_measurement_id=raw.id,
                job_id=job.id,
                data_source_id=source.id,
                acquisition_id=segment.acquisition_id,
                acquisition_source_segment_id=segment.id,
                measurement_type_id=metric.id,
                time_hours=0,
                value_numeric=1,
                quality="good",
            )
            db.add(normalized)
            db.flush()
            curated = Measurement(
                id=uuid4(),
                workspace_id=run.workspace_id,
                run_id=run.id,
                acquisition_id=segment.acquisition_id,
                acquisition_source_segment_id=segment.id,
                observation_origin=source_cell_origin(source.id, 0, "Probe"),
                normalized_measurement_id=normalized.id,
                ingestion_job_id=job.id,
                measurement_type_id=metric.id,
                time_hours=0,
                value_numeric=1,
                quality="good",
            )
            db.add(curated)
            db.flush()
            jobs.append(job)
            raw_rows.append(raw)
            normalized_rows.append(normalized)
            curated_rows.append(curated)
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="S1", sample_time_hours=0)
        db.add(sample)
        db.flush()
        projected_assay = AssayResult(
            id=uuid4(),
            sample_id=sample.id,
            run_id=run.id,
            data_source_id=sources[0].id,
            measurement_id=curated_rows[0].id,
            measurement_type_id=metric.id,
            value_numeric=1,
            acquisition_id=segments[0].acquisition_id,
            acquisition_source_segment_id=segments[0].id,
            observation_origin=curated_rows[0].observation_origin,
        )
        db.add(projected_assay)
        db.commit()
        yield (
            db,
            dict(
                workspace=workspace,
                foreign=foreign,
                run=run,
                other_run=other_run,
                metric=metric,
                sources=sources,
                segments=segments,
                jobs=jobs,
                raw=raw_rows,
                normalized=normalized_rows,
                curated=curated_rows,
                sample=sample,
                assay=projected_assay,
            ),
        )
    engine.dispose()


def test_source_segments_require_explicit_coordinate_declarations_to_share(observations):
    db, rows = observations
    first, second = rows["segments"]
    assert first.acquisition_id != second.acquisition_id
    acquisition = db.get_one(Acquisition, first.acquisition_id)
    reused = ensure_source_segment(
        db,
        rows["sources"][0],
        channel_key="Probe",
        channel_kind="parser_column",
        coordinate_frame="source_relative",
    )
    assert reused.id == first.id
    with pytest.raises(ValueError, match="declared native origin"):
        ensure_source_segment(
            db,
            rows["sources"][2],
            channel_key="Probe",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
            acquisition_id=acquisition.id,
        )
    shared = ensure_source_segment(
        db,
        rows["sources"][2],
        channel_key="Probe",
        channel_kind="parser_column",
        coordinate_frame="source_relative",
        acquisition_id=acquisition.id,
        declared_native_origin=acquisition.native_origin,
    )
    db.commit()
    assert shared.acquisition_id == acquisition.id
    assert shared.mapping_policy == "explicit_segment"
    assert acquisition.native_origin["data_source_id"] == str(rows["sources"][0].id)
    with pytest.raises(ValueError, match="cannot be reassigned"):
        ensure_source_segment(
            db,
            rows["sources"][1],
            channel_key="Probe",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
            acquisition_id=acquisition.id,
            declared_native_origin=acquisition.native_origin,
        )


def test_one_sample_can_have_independent_imports_and_manual_assay_origins(observations):
    db, rows = observations
    fingerprint = unit_evidence_fingerprints(db)[str(rows["metric"].id)]
    results = []
    for _ in range(2):
        source = DataSource(
            id=uuid4(),
            workspace_id=rows["workspace"].id,
            run_id=rows["run"].id,
            source_kind="assay",
            source_type="csv_upload",
        )
        db.add(source)
        db.flush()
        segment = ensure_source_segment(
            db,
            source,
            channel_key="assay_results",
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
        )
        results.append(
            create_assay_result(
                db,
                workspace_id=rows["workspace"].id,
                sample=rows["sample"],
                metric=rows["metric"],
                unit=None,
                resolver=UnitResolver([]),
                value_numeric=3,
                catalogue_fingerprint=fingerprint,
                data_source_id=source.id,
                acquisition_source_segment=segment,
            )
        )
    manual = create_assay_result(
        db,
        workspace_id=rows["workspace"].id,
        sample=rows["sample"],
        metric=rows["metric"],
        unit=None,
        resolver=UnitResolver([]),
        value_numeric=4,
        catalogue_fingerprint=fingerprint,
    )
    db.commit()
    assert len({result.acquisition_id for result in [*results, manual]}) == 3
    assert {result.sample_id for result in [*results, manual]} == {rows["sample"].id}
    assert manual.data_source_id is manual.acquisition_source_segment_id is None
    assert manual.observation_origin == {"kind": "manual_entry", "entry_id": str(manual.id)}
    assert {result.observation_origin["data_source_id"] for result in results} == {
        str(result.data_source_id) for result in results
    }


@pytest.mark.parametrize(
    "attack",
    [
        "raw_channel",
        "normalized_stream",
        "curated_stream",
        "assay_projection_missing",
        "assay_projection_segment",
        "assay_cell_origin",
        "assay_time_series_cell",
        "assay_run",
    ],
)
def test_direct_children_cannot_cross_recorded_lineage(observations, attack):
    db, rows = observations
    source, segment = rows["sources"][0], rows["segments"][1]
    identity = dict(acquisition_id=segment.acquisition_id, acquisition_source_segment_id=segment.id)
    common = dict(id=uuid4(), measurement_type_id=rows["metric"].id, value_numeric=2)
    if attack == "raw_channel":
        candidate = MeasurementRaw(
            id=uuid4(),
            job_id=rows["jobs"][0].id,
            data_source_id=source.id,
            row_index=1,
            column_name="Probe",
            time_hours=1,
            value_numeric=2,
            **identity,
        )
    elif attack == "normalized_stream":
        db.delete(rows["curated"][0])
        db.delete(rows["normalized"][0])
        db.flush()
        candidate = MeasurementNormalized(
            raw_measurement_id=rows["raw"][0].id,
            job_id=rows["jobs"][0].id,
            data_source_id=source.id,
            time_hours=1,
            **common,
            **identity,
        )
    elif attack == "curated_stream":
        candidate = Measurement(
            workspace_id=rows["workspace"].id,
            run_id=rows["run"].id,
            normalized_measurement_id=rows["normalized"][0].id,
            observation_origin=rows["curated"][0].observation_origin,
            time_hours=1,
            **common,
            **identity,
        )
    elif attack == "assay_projection_segment":
        acquisition = db.get_one(Acquisition, rows["segments"][0].acquisition_id)
        shared = ensure_source_segment(
            db,
            rows["sources"][2],
            channel_key="Probe",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
            acquisition_id=acquisition.id,
            declared_native_origin=acquisition.native_origin,
        )
        candidate = AssayResult(
            sample_id=rows["sample"].id,
            run_id=rows["run"].id,
            measurement_id=rows["curated"][0].id,
            acquisition_id=acquisition.id,
            acquisition_source_segment_id=shared.id,
            observation_origin=rows["curated"][0].observation_origin,
            **common,
        )
    elif attack == "assay_cell_origin":
        candidate = AssayResult(
            sample_id=rows["sample"].id,
            run_id=rows["run"].id,
            data_source_id=source.id,
            acquisition_id=rows["segments"][0].acquisition_id,
            acquisition_source_segment_id=rows["segments"][0].id,
            method="synthetic_csv",
            result_metadata={"synthetic": True, "column_name": "Probe", "source_row_index": 0},
            observation_origin=rows["curated"][1].observation_origin,
            **common,
        )
    elif attack == "assay_time_series_cell":
        candidate = AssayResult(
            sample_id=rows["sample"].id,
            run_id=rows["run"].id,
            data_source_id=source.id,
            acquisition_id=rows["segments"][0].acquisition_id,
            acquisition_source_segment_id=rows["segments"][0].id,
            method="synthetic_csv",
            observation_origin=rows["curated"][0].observation_origin,
            **common,
        )
    elif attack == "assay_projection_missing":
        candidate = AssayResult(
            sample_id=rows["sample"].id,
            run_id=rows["run"].id,
            measurement_id=rows["curated"][0].id,
            **common,
        )
    else:
        foreign_acquisition = Acquisition(
            id=uuid4(),
            workspace_id=rows["foreign"].id,
            run_id=rows["other_run"].id,
            source_kind="assay",
            identity_status="recorded",
            native_origin={
                "schema_version": 1,
                "kind": "manual_entry",
                "entry_id": str(common["id"]),
            },
        )
        db.add(foreign_acquisition)
        db.flush()
        candidate = AssayResult(
            sample_id=rows["sample"].id,
            run_id=rows["run"].id,
            acquisition_id=foreign_acquisition.id,
            observation_origin={"kind": "manual_entry", "entry_id": str(common["id"])},
            **common,
        )
    db.add(candidate)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_a_projection_keeps_its_identity_when_its_measurement_is_deleted(observations):
    db, rows = observations
    db.delete(rows["curated"][0])
    db.commit()
    db.refresh(rows["assay"])
    assert rows["assay"].measurement_id is None
    assert rows["assay"].acquisition_id == rows["segments"][0].acquisition_id
    assert rows["assay"].observation_origin == source_cell_origin(rows["sources"][0].id, 0, "Probe")


def test_unlinking_a_projection_cannot_also_move_it(observations):
    db, rows = observations
    unlink = (
        update(AssayResult)
        .where(AssayResult.id == rows["assay"].id)
        .values(measurement_id=None, data_source_id=rows["sources"][1].id)
    )
    with pytest.raises(IntegrityError, match="not on an assay acquisition"):
        db.execute(unlink)
    db.rollback()


@pytest.mark.parametrize(
    "attack",
    [
        "acquisition_workspace",
        "acquisition_run",
        "acquisition_frame",
        "segment_source",
        "source_parser",
        "raw_column",
        "raw_position",
        "normalized_acquisition",
        "curated_origin",
        "assay_projection",
    ],
)
def test_parent_changes_cannot_reinterpret_existing_observations(observations, attack):
    db, rows = observations
    acquisition = db.get(Acquisition, rows["segments"][0].acquisition_id)
    actions = {
        "acquisition_workspace": (acquisition, "workspace_id", rows["foreign"].id),
        "acquisition_run": (acquisition, "run_id", rows["other_run"].id),
        "acquisition_frame": (
            acquisition,
            "native_origin",
            {"schema_version": 1, "kind": "absolute_utc"},
        ),
        "segment_source": (rows["segments"][0], "data_source_id", rows["sources"][1].id),
        "source_parser": (rows["sources"][0], "parser_version", "rewritten"),
        "raw_column": (rows["raw"][0], "column_name", "Other probe"),
        "raw_position": (rows["raw"][0], "row_index", 25),
        "normalized_acquisition": (
            rows["normalized"][0],
            "acquisition_id",
            rows["segments"][1].acquisition_id,
        ),
        "curated_origin": (
            rows["curated"][0],
            "observation_origin",
            rows["curated"][1].observation_origin,
        ),
        "assay_projection": (rows["assay"], "measurement_id", rows["curated"][1].id),
    }
    target, attribute, value = actions[attack]
    setattr(target, attribute, value)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    assert (
        db.scalar(select(Measurement.id).where(Measurement.id == rows["curated"][0].id)) is not None
    )
