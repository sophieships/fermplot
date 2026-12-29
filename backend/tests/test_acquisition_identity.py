"""Recorded streams preserve independent observations and database-enforced lineage."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    Acquisition,
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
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
        jobs, channels = [], []
        for source, segment in zip(sources[:2], segments, strict=True):
            job = IngestionJob(
                id=uuid4(),
                data_source_id=source.id,
                status="completed",
                completed_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.flush()
            channel = MeasurementChannel(
                id=uuid4(),
                workspace_id=run.workspace_id,
                run_id=run.id,
                data_source_id=source.id,
                ingestion_job_id=job.id,
                acquisition_id=segment.acquisition_id,
                acquisition_source_segment_id=segment.id,
                chunk_no=0,
                column_name="Probe",
                measurement_type_id=metric.id,
                unit_resolution="absent",
                time_hours=[0.0],
                value=[1.0],
                row_index=[0],
                point_count=1,
                first_time_hours=0.0,
                last_time_hours=0.0,
                min_value=1.0,
                max_value=1.0,
                last_value=1.0,
            )
            db.add(channel)
            db.flush()
            jobs.append(job)
            channels.append(channel)
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="S1", sample_time_hours=0)
        db.add(sample)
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
                channels=channels,
                sample=sample,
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
        "channel_segment",
        "assay_cell_origin",
        "assay_time_series_cell",
        "assay_run",
    ],
)
def test_direct_children_cannot_cross_recorded_lineage(observations, attack):
    db, rows = observations
    source, segment = rows["sources"][0], rows["segments"][1]
    common = dict(id=uuid4(), measurement_type_id=rows["metric"].id, value_numeric=2)
    if attack == "channel_segment":
        candidate = MeasurementChannel(
            id=uuid4(),
            workspace_id=rows["workspace"].id,
            run_id=rows["run"].id,
            data_source_id=source.id,
            ingestion_job_id=rows["jobs"][0].id,
            acquisition_id=segment.acquisition_id,
            acquisition_source_segment_id=segment.id,
            chunk_no=1,
            column_name="Probe",
            measurement_type_id=rows["metric"].id,
            unit_resolution="absent",
            time_hours=[1.0],
            value=[2.0],
            row_index=[1],
            point_count=1,
            first_time_hours=1.0,
            last_time_hours=1.0,
            min_value=2.0,
            max_value=2.0,
            last_value=2.0,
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
            observation_origin=source_cell_origin(rows["sources"][1].id, 0, "Probe"),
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
            observation_origin=source_cell_origin(source.id, 0, "Probe"),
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


@pytest.mark.parametrize(
    "attack",
    [
        "acquisition_workspace",
        "acquisition_run",
        "acquisition_frame",
        "segment_source",
        "source_parser",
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
    }
    target, attribute, value = actions[attack]
    setattr(target, attribute, value)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    assert (
        db.scalar(
            select(MeasurementChannel.id).where(MeasurementChannel.id == rows["channels"][0].id)
        )
        is not None
    )
