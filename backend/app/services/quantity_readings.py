"""Bounded pages of the observations preserved with a published run quantity."""

from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AnalysisRun,
    RunQuantity,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
)
from app.schemas.retained_inputs import RetainedObservation
from app.schemas.run_quantities import QuantityReading, QuantityReadings
from app.services.retained_input_files import read_retained_chunk
from app.services.retained_storage import RetainedStorageError
from app.services.upload_storage import resolve_upload_storage_dir


def read_quantity_observations(
    db: Session, workspace_id: UUID, run_id: UUID, analysis_id: UUID, offset: int
) -> QuantityReadings:
    """Read original canonical values and resolver decisions from the frozen input files."""
    manifest = db.scalar(
        select(ScientificInputManifest)
        .join_from(
            ScientificInputManifest,
            AnalysisRun,
            AnalysisRun.input_manifest_id == ScientificInputManifest.id,
        )
        .join_from(AnalysisRun, RunQuantity, RunQuantity.analysis_run_id == AnalysisRun.id)
        .where(
            RunQuantity.workspace_id == workspace_id,
            RunQuantity.run_id == run_id,
            RunQuantity.analysis_run_id == analysis_id,
        )
    )
    if manifest is None:
        raise NotVisible()
    units = {item["id"]: item["symbol"] for item in manifest.context["units"]}
    chunk = ScientificManifestChunk
    blobs = db.execute(
        select(chunk.record_count, ScientificBlob)
        .join(ScientificBlob, chunk.blob_id == ScientificBlob.id)
        .where(
            chunk.workspace_id == workspace_id,
            chunk.manifest_id == manifest.id,
            chunk.kind == "observations",
        )
        .order_by(chunk.ordinal)
    ).all()
    readings = []
    deadline = monotonic() + 5

    def checkpoint() -> None:
        if monotonic() > deadline:
            raise Refusal(RefusalKind.DEADLINE_EXCEEDED, "quantity_inputs_timeout")

    for count, blob in blobs:
        if offset >= count:
            offset -= count
            continue
        try:
            payload = read_retained_chunk(
                resolve_upload_storage_dir(),
                blob.storage_key,
                blob.sha256,
                blob.format_version,
                checkpoint=checkpoint,
            )
        except (RetainedStorageError, FileNotFoundError) as exc:
            raise Refusal(
                RefusalKind.CONFLICT,
                "quantity_inputs_unavailable",
                message="Cannot verify the saved readings. Ask an administrator to check storage.",
            ) from exc
        for line in payload.splitlines()[offset : offset + 200 - len(readings)]:
            record = RetainedObservation.model_validate_json(line)
            time = record.evaluation_time_hours
            value = record.canonical_value
            readings.append(
                QuantityReading(
                    role=record.input_key,
                    time_hours=time.decode() if time.kind == "finite" else None,
                    value=value.decode() if value.kind == "finite" else None,
                    unit=units.get(str(record.canonical_unit_id)),
                    quality=record.quality,
                    censoring=record.censoring,
                    exclusion=record.exclusion,
                    sample=record.sample_code,
                )
            )
        offset = 0
        if len(readings) == 200:
            break
    return QuantityReadings(total=sum(count for count, _ in blobs), readings=readings)
