"""A persisted run and the source rows its export bundle reads."""

import io
import json
import zipfile
from collections.abc import Iterator, Sequence
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementType,
    Run,
    Sample,
    Unit,
    UploadedFile,
    Vessel,
    Workspace,
)
from app.schemas.auth import Principal
from app.services.acquisitions import CoordinateFrame, ensure_source_segment
from app.services.measurement_channels import write_generation_channels
from app.services.run_export import iter_run_bundle
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from tests.scientific_read_fixtures import (
    FixtureReading,
    _to_channel_point,
    legacy_manual_acquisition,
)

NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


class ExportRun:
    """One stored run, its workspace admin, and builders for what the bundle carries."""

    def __init__(self, db: Session, principal_factory) -> None:
        self.db = db
        workspace = Workspace(id=uuid4(), slug="export-lab", name="Export lab")
        db.add(workspace)
        db.flush()
        self.actor: Principal = principal_factory("admin", workspace_id=workspace.id)
        self.run = Run(
            workspace_id=workspace.id,
            name="Fed-batch #7",
            description="pilot",
            status="completed",
            origin_ts_utc=NOW,
            origin_kind="declared",
            data_revision=0,
        )
        self.add(self.run)

    def add(self, *rows) -> None:
        self.db.add_all(rows)
        self.db.flush()

    def metric(self, code: str, unit: str) -> MeasurementType:
        """Return the metric ``code``, defining it or its canonical unit where the catalog has none."""
        metric = self.db.scalar(select(MeasurementType).where(MeasurementType.code == code))
        if metric is None:
            metric = MeasurementType(code=code, name=code)
        if metric.default_unit_id is None:
            canonical = self.db.scalar(select(Unit).where(Unit.symbol == unit))
            if canonical is None:
                canonical = Unit(symbol=unit, name=unit, unit_type="export_test")
                self.add(canonical)
            metric.default_unit_id = canonical.id
        self.add(metric)
        return metric

    def source(self, **fields) -> DataSource:
        source = DataSource(
            **{
                "workspace_id": self.run.workspace_id,
                "run_id": self.run.id,
                "source_kind": "timeseries",
                "source_type": "csv_upload",
                **fields,
            }
        )
        self.add(source)
        return source

    def upload(self, filename: str, file_path: str | None, **source_fields) -> DataSource:
        uploaded = UploadedFile(
            workspace_id=self.run.workspace_id, filename=filename, file_path=file_path, file_size=1
        )
        self.add(uploaded)
        return self.source(uploaded_file_id=uploaded.id, **source_fields)

    def channel(
        self,
        times: Sequence[float],
        values: Sequence[float] | None = None,
        *,
        code: str = "od_600",
        unit: str = "AU",
        column: str | None = None,
        coordinate_frame: CoordinateFrame = "absolute_utc",
        display: str | None = None,
        quality: str = "good",
        reason: str | None = None,
        source: DataSource | None = None,
        joins: AcquisitionSourceSegment | None = None,
    ) -> AcquisitionSourceSegment:
        """Store one source column of a metric, withheld for ``reason`` when one is named.

        ``joins`` records the column on the acquisition of an earlier one.
        """
        metric = self.metric(code, unit)
        source = source or self.source()
        column = column or code
        segment = ensure_source_segment(
            self.db,
            source,
            channel_key=column,
            channel_kind="parser_column",
            coordinate_frame=coordinate_frame,
            acquisition_id=joins.acquisition_id if joins else None,
            declared_native_origin=(
                self.db.get_one(Acquisition, joins.acquisition_id).native_origin if joins else None
            ),
        )
        job = IngestionJob(data_source_id=source.id, status="completed", completed_at=NOW)
        self.add(job)
        catalogue = {} if reason else unit_evidence_fingerprints(self.db)
        points = [
            _to_channel_point(
                FixtureReading(
                    run_id=self.run.id,
                    workspace_id=self.run.workspace_id,
                    measurement_type_id=metric.id,
                    measurement_type_version=metric.current_version,
                    unit_id=metric.default_unit_id,
                    unit_resolution="absent" if reason == "reported_unit_missing" else None,
                    time_hours=time,
                    value_numeric=value,
                    quality=quality,
                    measurement_metadata={"variable_display_name": display},
                ),
                source_id=source.id,
                segment=segment,
                column_name=column,
                ordinal=ordinal,
                catalogue=catalogue,
            )
            for ordinal, (time, value) in enumerate(
                zip(times, values if values is not None else [1.0] * len(times), strict=True)
            )
        ]
        write_generation_channels(self.db, job.id, points)
        return segment

    def assay(
        self, sample: Sample, *, unit: str | None = "g/L", resolved: bool = True, **fields
    ) -> AssayResult:
        """Store a glucose result on ``sample``, with its lineage and unit evidence if resolved."""
        metric = self.metric("glucose", "g/L")
        reported = self.db.scalar(select(Unit).where(Unit.symbol == unit)) if unit else None
        result = AssayResult(
            id=uuid4(),
            sample_id=sample.id,
            run_id=self.run.id,
            measurement_type_id=metric.id,
            measurement_type_version=metric.current_version,
            unit_id=reported.id if reported else None,
            **fields,
        )
        if resolved:
            result.acquisition_id = legacy_manual_acquisition(
                self.db, run=self.run, entry_id=result.id
            ).id
            result.observation_origin = {"kind": "manual_entry", "entry_id": str(result.id)}
            result.canonical_unit_id = metric.default_unit_id
            result.canonical_value_numeric = result.value_numeric
            record_assay_unit_evidence(
                result,
                metric,
                reported,
                self.db.get_one(Unit, metric.default_unit_id),
                catalogue_fingerprint=unit_evidence_fingerprints(self.db)[str(metric.id)],
            )
        self.add(result)
        return result

    def sample(self, **fields) -> Sample:
        sample = Sample(run_id=self.run.id, **{"sample_code": "S-001", **fields})
        self.add(sample)
        return sample

    def stream(self, include, actor: Principal | None = None) -> Iterator[bytes]:
        self.db.expire_all()
        return iter_run_bundle(self.db, actor or self.actor, self.run, frozenset(include))

    def bundle(self, include, actor: Principal | None = None):
        """Return the bundle's chunks and the archive they form."""
        return _archive(list(self.stream(include, actor)))


def _archive(chunks: list[bytes]) -> tuple[list[bytes], zipfile.ZipFile]:
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    return chunks, archive


@pytest.fixture
def export_run(guarded_database, principal_factory) -> Iterator[ExportRun]:
    """Open a session on a stored run with nothing recorded on it yet."""
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            yield ExportRun(db, principal_factory)
    finally:
        engine.dispose()


def _manifest(archive):
    return json.loads(archive.read("manifest.json"))


@pytest.fixture
def bench_vessel(export_run):
    vessel = Vessel(
        workspace_id=export_run.run.workspace_id,
        name="Bench vessel",
        total_volume_l=3,
        tank_diameter_m=0.13,
        impeller_type="rushton_turbine",
        impeller_count=1,
        impeller_diameter_m=0.06,
        power_number=5,
        power_number_origin="vendor_sheet",
        power_number_reference="Vendor sheet, p. 2",
        baffle_count=4,
        sparger_type="ring",
    )
    export_run.add(vessel)
    export_run.run.vessel_id = vessel.id
    return vessel
