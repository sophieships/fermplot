"""Literal CSV and manual fixtures for contracts the company corpus cannot express."""

import json
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from app.models.domain import (
    AssayResult,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    ProcessPhase,
    RunEvent,
    Unit,
)
from app.services.acquisitions import source_cell_origin
from app.services.sample_writes import convert_assay_value, create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.services.unit_resolution import load_unit_resolver
from tests.scientific_read_fixtures import (
    insert_legacy_assay_projection,
    legacy_manual_acquisition,
)
from tests.scientific_regression.profile import FIXTURES

ABSENT_RUN = UUID("10000000-0000-4000-8000-000000000001")
ABSENT_ACQUISITION = UUID("10000000-0000-4000-8000-000000000002")


def confirm_probes(db, source):
    """Exercise acquisition selection after the two probes have been identified."""
    definition = json.loads((FIXTURES / "edge-input.json").read_text())
    for probe in definition["confirmed_probes"]:
        metric = db.scalars(
            select(MeasurementType).where(MeasurementType.code == probe["metric"])
        ).one()
        unit = db.scalars(select(Unit).where(Unit.symbol == probe["unit"])).one()
        db.add(
            MetricMapping(
                data_source_id=source.id,
                column_name=probe["column"],
                measurement_type_id=metric.id,
                unit_id=unit.id,
                unit_origin="header",
                unit_resolution="resolved",
                unit_symbol_raw=unit.symbol,
                resolution_method="manual",
                is_confirmed=True,
            )
        )
    db.flush()


def create_aligned_marks(db, run, clock):
    """Author the hour 1-3 exponential phase in hours and as instants, and an hour 2 event."""
    db.add_all(
        [
            ProcessPhase(
                id=uuid4(),
                run_id=run.id,
                phase_type="exponential",
                start_time_hours=1.0,
                end_time_hours=3.0,
            ),
            ProcessPhase(
                id=uuid4(),
                run_id=run.id,
                phase_type="exponential-instants",
                start_ts_utc=clock + timedelta(hours=1),
                end_ts_utc=clock + timedelta(hours=3),
            ),
            RunEvent(
                id=uuid4(),
                run_id=run.id,
                event_type="doubling",
                event_ts_utc=clock + timedelta(hours=2),
                time_source="manual",
            ),
        ]
    )


def reporting_limit_input():
    return json.loads((FIXTURES / "edge-censoring-input.json").read_text())


def create_reporting_limit_assays(db, run, metric, method, readings):
    unit = db.get_one(Unit, metric.default_unit_id)
    fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
    resolver = load_unit_resolver(db)
    for reading in readings:
        hours = reading["time_hours"]
        sample = create_sample(
            db,
            run_id=run.id,
            run_origin=run.origin_ts_utc,
            sample_code=f"reporting-limit-hour-{hours}",
            sample_time_hours=hours,
        )
        create_assay_result(
            db,
            workspace_id=run.workspace_id,
            sample=sample,
            metric=metric,
            unit=unit,
            resolver=resolver,
            catalogue_fingerprint=fingerprint,
            method=method,
            value_numeric=reading["value"],
            censoring=reading["censoring"],
        )


def create_manual_edges(db, run, metric):
    definition = json.loads((FIXTURES / "edge-input.json").read_text())
    phase = definition["phase"]
    db.add(
        ProcessPhase(
            id=uuid4(),
            run_id=run.id,
            phase_type=phase["type"],
            start_ts_utc=run.origin_ts_utc + timedelta(hours=phase["start_hours"]),
            end_ts_utc=run.origin_ts_utc + timedelta(hours=phase["end_hours"]),
            start_time_hours=phase["start_hours"],
            end_time_hours=phase["end_hours"],
        )
    )
    for event in definition["events"]:
        db.add(
            RunEvent(
                id=uuid4(),
                run_id=run.id,
                event_type=event["type"],
                event_kind=event["kind"],
                kind_origin={"kind": "person"},
                event_ts_utc=run.origin_ts_utc + timedelta(hours=event["time_hours"]),
                time_source="manual",
            )
        )
    sample = create_sample(
        db,
        run_id=run.id,
        run_origin=run.origin_ts_utc,
        sample_code=definition["sample"]["code"],
        sample_time_hours=definition["sample"]["time_hours"],
    )
    unit = db.get_one(Unit, metric.default_unit_id)
    fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
    resolver = load_unit_resolver(db)
    for result in definition["manual_results"]:
        result_id = uuid4()
        origin = {"kind": "manual_entry", "entry_id": str(result_id)}
        acquisition = legacy_manual_acquisition(db, run=run, entry_id=result_id)
        recorded = AssayResult(
            id=result_id,
            run_id=run.id,
            sample_id=sample.id,
            acquisition_id=acquisition.id,
            observation_origin=origin,
            measurement_type_id=metric.id,
            measurement_type_version=metric.current_version,
            unit_id=unit.id,
            value_numeric=result["value"],
            value_text=result["text"],
            # The historical writer stored a JSON null, which appears in retained evidence.
            value_json=None,
            method=result["method"],
        )
        convert_assay_value(recorded, metric, unit, resolver, fingerprint, None)
        db.add(recorded)
    channel = db.scalar(
        select(MeasurementChannel)
        .where(
            MeasurementChannel.run_id == run.id,
            MeasurementChannel.measurement_type_id == metric.id,
        )
        .order_by(MeasurementChannel.first_time_hours, MeasurementChannel.chunk_no)
    )
    earliest = min(
        range(channel.point_count),
        key=lambda i: (channel.time_hours[i], channel.row_index[i]),
    )
    alias = AssayResult(
        id=uuid4(),
        run_id=run.id,
        sample_id=sample.id,
        data_source_id=channel.data_source_id,
        acquisition_id=channel.acquisition_id,
        acquisition_source_segment_id=channel.acquisition_source_segment_id,
        observation_origin=source_cell_origin(
            channel.data_source_id, channel.row_index[earliest], channel.column_name
        ),
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=unit.id,
        canonical_unit_id=unit.id,
        value_numeric=channel.value[earliest],
        canonical_value_numeric=channel.value[earliest],
        method="projection",
        quality="good",
    )
    record_assay_unit_evidence(alias, metric, unit, unit, catalogue_fingerprint=fingerprint)
    insert_legacy_assay_projection(db, alias)
