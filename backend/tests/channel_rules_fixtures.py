"""Channel-rules files, revisions and the state a source is left in, for the channel-rules tests."""

from collections import Counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.scientific_eligibility import EVIDENCE_KEY
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _staged,
    metric_rule,
)

GLUCOSE, SETPOINT = "Glucosee (mg/L)", "Temp SP (°C)"
CSV = f"Time (h),{GLUCOSE},{SETPOINT}\n0,1.5,37\n1,1.25,37\n".encode()
LAYOUT = document(["Time (h)", GLUCOSE, SETPOINT], [HOURS, value(), value()])
IGNORE = {"action": "ignore", "reason": "setpoint"}
STALE = "source_profile_rules_stale"
NOT_FOUND = (404, {"code": "not_found"})


def glucose_rules() -> dict[str, dict]:
    """Return rules binding the misspelt glucose channel to glucose and ignoring the setpoint."""
    return {GLUCOSE: metric_rule("glucose", "mg/L"), SETPOINT: IGNORE}


def revision_channels(client, headers, profile_id, revision_id) -> dict:
    """Return the pinned channel rules a revision reads back."""
    response = client.get(
        f"/api/source-profiles/{profile_id}/revisions/{revision_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["channels"]


def rules_upload(
    client, headers, revision_id: str, content: bytes = CSV, *, filename: str = "reader.csv"
):
    """Upload the rules file, or ``content``, under a revision, on a new run."""
    return client.post(
        "/api/upload",
        data={"timezone": "UTC", "source_profile_revision_id": revision_id},
        files={"file": (filename, content)},
        headers=keyed(headers),
    )


def uploaded(client, headers, revision_id: str, content: bytes = CSV) -> str:
    """Upload the rules file, or ``content``, under a revision and return its job id."""
    response = rules_upload(client, headers, revision_id, content)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def apply(client, headers, source_id, revision_id: str):
    """Ask for the source to be pinned to a revision's channel rules and reprocessed."""
    return client.post(
        f"/api/data-sources/{source_id}/channel-rules",
        json={"source_profile_revision_id": revision_id},
        headers=keyed(headers),
    )


def ingested_under_rules(client, headers) -> tuple[str, str, str, UUID]:
    """Ingest the rules file under a first revision and return the ids it made."""
    staged_id = _staged(client, headers, "reader.csv", CSV)
    profile_id, first = _approved_revision(
        client, headers, staged_id, LAYOUT, channels=glucose_rules()
    )
    job_id = uploaded(client, headers, first)
    _ingest()
    return staged_id, profile_id, first, source_state(job_id)["source_id"]


def pins(source_id: UUID) -> tuple[str, str, int]:
    """Return a source's interpretation revision, its rules revision and its job count."""
    with Session(engine) as db:
        source = db.get_one(DataSource, source_id)
        jobs = db.scalars(select(IngestionJob.id).where(IngestionJob.data_source_id == source_id))
        return (
            str(source.source_profile_revision_id),
            str(source.channel_rules_revision_id),
            len(jobs.all()),
        )


def _counted(db: Session, source_id: UUID, layer: str) -> Counter:
    query = select(MeasurementRaw.column_name).where(MeasurementRaw.data_source_id == source_id)
    if layer != "raw":
        query = query.join(
            MeasurementNormalized, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id
        )
    if layer == "curated":
        query = query.join(
            Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id
        )
    return Counter(db.scalars(query))


def source_state(job_id: str) -> dict:
    """Return a job's outcome and its source's mappings, row counts and mapping evidence."""
    with Session(engine) as db:
        job = db.get_one(IngestionJob, UUID(job_id))
        source_id = job.data_source_id
        metrics = {row.id: row.code for row in db.scalars(select(MeasurementType))}
        units = {row.id: row.symbol for row in db.scalars(select(Unit))}
        mappings = db.scalars(
            select(MetricMapping).where(MetricMapping.data_source_id == source_id)
        ).all()
        evidence = db.scalars(
            select(MeasurementNormalized.norm_metadata[EVIDENCE_KEY]).where(
                MeasurementNormalized.data_source_id == source_id
            )
        ).all()
        detail = job.error_detail or {}
        return {
            "job": (job.status, detail.get("code"), detail.get("rules")),
            "source_id": source_id,
            "run_id": str(db.get_one(DataSource, source_id).run_id),
            "mappings": {
                row.column_name: (
                    row.resolution_method,
                    metrics.get(row.measurement_type_id),
                    units.get(row.unit_id),
                    row.is_confirmed,
                    row.ignore_reason,
                )
                for row in mappings
            },
            "rows": {
                layer: _counted(db, source_id, layer) for layer in ("raw", "normalized", "curated")
            },
            "evidence": {
                (item["mapping_resolution_method"], item.get("source_profile_revision_id"))
                for item in evidence
            },
            "normalize": (job.step_details or {}).get("normalize", {}),
        }
