"""Literal CSV and manual fixtures for contracts the company corpus cannot express."""

from uuid import UUID, uuid4
from datetime import timedelta
import json
from tests.scientific_regression.profile import FIXTURES

from sqlalchemy import select

from app.models.domain import (
    AssayResult,
    Measurement,
    MeasurementNormalized,
    RunEvent,
    ProcessPhase,
    Unit,
)
from app.services.audit_context import AuditContext
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.services.unit_resolution import load_unit_resolver

ABSENT_RUN = UUID("10000000-0000-4000-8000-000000000001")
ABSENT_ACQUISITION = UUID("10000000-0000-4000-8000-000000000002")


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
                event_ts_utc=run.origin_ts_utc + timedelta(hours=event["time_hours"]),
                time_source="manual",
            )
        )
    context = AuditContext(actor_name="scientific-regression", source="system")
    sample = create_sample(
        db,
        ctx=context,
        workspace_id=run.workspace_id,
        run_id=run.id,
        sample_code=definition["sample"]["code"],
        sample_time_hours=definition["sample"]["time_hours"],
    )
    unit = db.get(Unit, metric.default_unit_id)
    fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
    resolver = load_unit_resolver(db)
    for result in definition["manual_results"]:
        create_assay_result(
            db,
            ctx=context,
            workspace_id=run.workspace_id,
            sample=sample,
            metric=metric,
            unit=unit,
            resolver=resolver,
            catalogue_fingerprint=fingerprint,
            value_numeric=result["value"],
            value_text=result["text"],
            method=result["method"],
        )
    measurement = db.scalar(
        select(Measurement)
        .where(Measurement.run_id == run.id, Measurement.measurement_type_id == metric.id)
        .order_by(Measurement.time_hours, Measurement.id)
    )
    normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
    alias = AssayResult(
        id=uuid4(),
        run_id=run.id,
        sample_id=sample.id,
        data_source_id=normalized.data_source_id,
        acquisition_id=measurement.acquisition_id,
        acquisition_source_segment_id=measurement.acquisition_source_segment_id,
        observation_origin=measurement.observation_origin,
        measurement_id=measurement.id,
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=unit.id,
        canonical_unit_id=unit.id,
        value_numeric=measurement.value_numeric,
        canonical_value_numeric=measurement.value_numeric,
        method="projection",
        quality="good",
    )
    record_assay_unit_evidence(alias, metric, unit, unit, catalogue_fingerprint=fingerprint)
    db.add(alias)
    db.flush()
