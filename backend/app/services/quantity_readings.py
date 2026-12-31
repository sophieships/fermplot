"""Bounded pages of the observations preserved with a published run quantity."""

from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AnalysisRun,
    RunQuantity,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
)
from app.schemas.retained_inputs import RetainedObservation
from app.schemas.run_quantities import QuantityReading, QuantityReadings, SavedQuantityPlot
from app.services.quantity_inputs import quantity_plot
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
    include_plot = offset == 0
    qualities = manifest.context["spec"]["selection"]["quality"]
    readings = []
    groups: dict[
        tuple[str | None, str | None],
        tuple[list[tuple[float, float]], list[tuple[float, float, Censoring]]],
    ] = {}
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
        for line in payload.splitlines()[offset:]:
            if not include_plot and len(readings) == 200:
                break
            record = RetainedObservation.model_validate_json(line)
            time = record.evaluation_time_hours
            value = record.canonical_value
            hours = time.decode() if time.kind == "finite" else None
            number = value.decode() if value.kind == "finite" else None
            unit = units.get(str(record.canonical_unit_id))
            if record.exclusion == "result_censored" and not record.censoring:
                number = None
            if len(readings) < 200:
                readings.append(
                    QuantityReading(
                        role=record.input_key,
                        time_hours=hours,
                        value=number,
                        unit=unit,
                        quality=record.quality,
                        censoring=record.censoring,
                        exclusion=record.exclusion,
                        sample=record.sample_code,
                    )
                )
            if (
                include_plot
                and hours is not None
                and number is not None
                and record.exclusion in {None, "result_censored"}
                and record.quality in qualities
            ):
                points, limits = groups.setdefault((record.input_key, unit), ([], []))
                if record.censoring is not None:
                    limits.append((hours, number, record.censoring))
                else:
                    points.append((hours, number))
        offset = 0
        checkpoint()
        if not include_plot and len(readings) == 200:
            break
    plots = [
        SavedQuantityPlot(role=role, unit=unit, **quantity_plot(points, limits).model_dump())
        for (role, unit), (points, limits) in groups.items()
    ]
    return QuantityReadings(total=sum(count for count, _ in blobs), readings=readings, plots=plots)
