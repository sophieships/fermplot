"""Streamed run export bundle: one ZIP carrying a run's data and provenance."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.authorization import scope_workspace_query
from app.core.measurement_identity import (
    measurement_metric_identity,
    metric_code_expression,
    split_measurement_type_row,
)
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    DataSource,
    Measurement,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.runs import RunDetail
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.csv_safety import SafeCsvWriter

BUNDLE_FORMAT_VERSION = 1

# Members each component contributes, and the order they are written in.
COMPONENT_MEMBERS: dict[str, tuple[str, ...]] = {
    "metadata": ("run.json", "curation_actions.json"),
    "timeseries": ("timeseries.csv",),
    "assays": ("assays.csv",),
    "events": ("events.csv",),
    "phases": ("phases.csv",),
    "sources": (),
    "audit": ("audit.jsonl",),
}
BUNDLE_COMPONENTS: tuple[str, ...] = tuple(COMPONENT_MEMBERS)
DEFAULT_COMPONENTS = ",".join(BUNDLE_COMPONENTS)
SOURCES_PREFIX = "sources/"
MANIFEST_MEMBER = "manifest.json"

# Hand the client a chunk once this much compressed archive has accumulated,
# so neither the archive nor a run's measurement history is held whole.
CHUNK_SIZE = 64 * 1024
ROW_BATCH = 1000

NOT_REQUESTED = "not requested"
AUDIT_REQUIRES_ADMIN = "requires an active workspace admin membership"
MISSING_SOURCE_FILE = "no stored file at the recorded path"
NO_SOURCE_PATH = "no durable path recorded for the upload"

TIMESERIES_HEADER = (
    "time_hours",
    "variable_code",
    "variable_display_name",
    "unit",
    "value",
    "quality",
)
ASSAYS_HEADER = (
    "sample_code",
    "sample_time_hours",
    "sample_ts_utc",
    "metric_code",
    "metric_display_name",
    "unit",
    "value",
    "quality",
    "method",
    "dilution_factor",
)
EVENTS_HEADER = (
    "id",
    "event_type",
    "event_ts_utc",
    "event_ts_raw",
    "time_source",
    "timezone",
    "description",
    "created_at",
    "created_by",
)
PHASES_HEADER = (
    "id",
    "phase_type",
    "start_event_id",
    "end_event_id",
    "start_ts_utc",
    "end_ts_utc",
    "start_time_hours",
    "end_time_hours",
    "description",
)
CURATION_ACTION_FIELDS = (
    "id",
    "action_type",
    "status",
    "actor",
    "reason",
    "note",
    "affected_measurement_ids",
    "selection_query",
    "before_state",
    "after_state",
    "audit_target_metadata",
    "reversed_action_id",
    "reversed_by_action_id",
    "created_at",
    "updated_at",
)


class _ChunkedBuffer(io.RawIOBase):
    """Unseekable sink that hands finished archive bytes to the caller.

    Refusing to seek is deliberate: it makes ``zipfile`` emit data descriptors
    instead of rewriting local headers, which is what allows the archive to be
    streamed as it is produced.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def writable(self) -> bool:
        """Report the sink as writable so zipfile accepts it."""
        return True

    def write(self, data: Any) -> int:
        """Buffer archive bytes until the caller drains them."""
        self._buffer += data
        return len(data)

    @property
    def pending(self) -> int:
        """Return how many bytes are waiting to be streamed."""
        return len(self._buffer)

    def take(self) -> bytes:
        """Return and clear the buffered bytes."""
        chunk = bytes(self._buffer)
        del self._buffer[:]
        return chunk


@dataclass(frozen=True)
class _Source:
    """One durable upload selected for the ``sources/`` bundle directory."""

    member: str
    filename: str
    path: Path


@dataclass(frozen=True)
class _SourceSelection:
    """Uploads the bundle carries, and the ones it cannot, with reasons."""

    included: list[_Source]
    omitted: list[dict[str, str]]


def parse_bundle_components(include: str) -> set[str]:
    """Parse the ``include`` query value into known bundle components.

    Args:
        include: Comma-separated component names.

    Returns:
        The requested components.

    Raises:
        ValueError: If a component is empty or unknown.
    """
    requested = [token.strip() for token in include.split(",")]
    unknown = sorted({token for token in requested if token not in COMPONENT_MEMBERS})
    if unknown:
        raise ValueError(
            f"unknown export components: {', '.join(repr(token) for token in unknown)}; "
            f"choose from {', '.join(BUNDLE_COMPONENTS)}"
        )
    return set(requested)


def bundle_filename(run: Run) -> str:
    """Build the attachment filename for one run bundle."""
    slug = re.sub(r"[^a-z0-9]+", "-", (run.name or "").lower()).strip("-") or "run"
    return f"{slug[:60]}-{str(run.id)[:8]}.zip"


def iter_run_bundle(
    db: Session,
    actor: Principal,
    run: Run,
    include: set[str],
) -> Iterator[bytes]:
    """Yield a ZIP bundle of one run without buffering the whole archive.

    Args:
        db: Session already scoped to the run's workspace by the caller.
        actor: Principal whose workspace role gates the audit member.
        run: Run resolved through the workspace guard.
        include: Components to write, from :func:`parse_bundle_components`.

    Yields:
        Archive byte chunks in write order.
    """
    audit_included = "audit" in include and _is_workspace_admin(actor)
    sources = (
        _resolve_sources(db, run)
        if "sources" in include
        else _SourceSelection(included=[], omitted=[])
    )
    buffer = _ChunkedBuffer()

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        _write_json(
            archive,
            MANIFEST_MEMBER,
            _manifest(db, run, include, sources=sources, audit_included=audit_included),
        )
        yield from _drain(buffer)

        if "metadata" in include:
            _write_json(archive, "run.json", _run_payload(run))
            yield from _write_json_array(
                archive, buffer, "curation_actions.json", _curation_actions(db, run)
            )
        if "timeseries" in include:
            yield from _write_csv(
                archive,
                buffer,
                "timeseries.csv",
                TIMESERIES_HEADER,
                _timeseries_rows(db, actor, run),
            )
        if "assays" in include:
            yield from _write_csv(
                archive, buffer, "assays.csv", ASSAYS_HEADER, _assay_rows(db, run)
            )
        if "events" in include:
            yield from _write_csv(
                archive, buffer, "events.csv", EVENTS_HEADER, _event_rows(db, run)
            )
        if "phases" in include:
            yield from _write_csv(
                archive, buffer, "phases.csv", PHASES_HEADER, _phase_rows(db, run)
            )
        for source in sources.included:
            yield from _write_source(archive, buffer, source)
        if audit_included:
            yield from _write_json_lines(archive, buffer, "audit.jsonl", _audit_rows(db, run))

    yield buffer.take()


def _is_workspace_admin(actor: Principal) -> bool:
    """Report whether the actor holds admin in the workspace it is acting in."""
    workspace = actor.active_workspace
    return workspace is not None and workspace.role == "admin"


def _drain(buffer: _ChunkedBuffer) -> Iterator[bytes]:
    """Yield buffered archive bytes once a full chunk has accumulated."""
    if buffer.pending >= CHUNK_SIZE:
        yield buffer.take()


def _write_json(archive: zipfile.ZipFile, member: str, payload: Any) -> None:
    """Write one small JSON member whose payload is already in memory."""
    archive.writestr(member, json.dumps(payload, indent=2, default=str))


def _open_text(archive: zipfile.ZipFile, member: str) -> io.TextIOWrapper:
    """Open a text-mode writer for one archive member."""
    return io.TextIOWrapper(
        archive.open(member, "w"), encoding="utf-8", newline="", write_through=True
    )


def _write_csv(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    member: str,
    header: Sequence[str],
    rows: Iterable[Sequence[Any]],
) -> Iterator[bytes]:
    """Write one CSV member row by row, yielding archive chunks as they fill."""
    with _open_text(archive, member) as stream:
        writer = SafeCsvWriter(stream)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)
            yield from _drain(buffer)
    yield from _drain(buffer)


def _write_json_array(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    member: str,
    payloads: Iterable[Any],
) -> Iterator[bytes]:
    """Write a JSON array member incrementally, one element at a time."""
    with _open_text(archive, member) as stream:
        stream.write("[")
        for index, payload in enumerate(payloads):
            separator = "," if index else ""
            stream.write(f"{separator}\n  {json.dumps(payload, default=str)}")
            yield from _drain(buffer)
        stream.write("\n]\n")
    yield from _drain(buffer)


def _write_json_lines(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    member: str,
    payloads: Iterable[Any],
) -> Iterator[bytes]:
    """Write one JSON object per line, yielding archive chunks as they fill."""
    with _open_text(archive, member) as stream:
        for payload in payloads:
            stream.write(f"{json.dumps(payload, default=str)}\n")
            yield from _drain(buffer)
    yield from _drain(buffer)


def _write_source(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    source: _Source,
) -> Iterator[bytes]:
    """Copy one durable upload into the archive without reading it whole."""
    with archive.open(source.member, "w") as member, source.path.open("rb") as stored:
        while chunk := stored.read(CHUNK_SIZE):
            member.write(chunk)
            yield from _drain(buffer)
    yield from _drain(buffer)


def _manifest(
    db: Session,
    run: Run,
    include: set[str],
    *,
    sources: _SourceSelection,
    audit_included: bool,
) -> dict[str, Any]:
    """Describe what the bundle carries and why anything is missing."""
    components: dict[str, Any] = {}
    for component, members in COMPONENT_MEMBERS.items():
        if component not in include:
            components[component] = {"included": False, "reason": NOT_REQUESTED}
        elif component == "audit" and not audit_included:
            components[component] = {"included": False, "reason": AUDIT_REQUIRES_ADMIN}
        elif component == "sources":
            components[component] = {
                "included": True,
                "members": [source.member for source in sources.included],
                "omitted": sources.omitted,
            }
        else:
            components[component] = {"included": True, "members": list(members)}

    manifest: dict[str, Any] = {
        "bundle_format_version": BUNDLE_FORMAT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run": {"id": str(run.id), "name": run.name},
        "csv_formula_escaping": (
            "cells starting with =, +, -, @, TAB or CR are prefixed with an apostrophe"
        ),
        "components": components,
    }
    if "timeseries" in include:
        manifest["metric_versions"] = _metric_versions(db, run)
    return manifest


def _run_payload(run: Run) -> dict[str, Any]:
    """Serialize the run detail record that the API also serves."""
    return RunDetail(
        id=str(run.id),
        name=run.name,
        description=run.description,
        status=run.status,
        timezone=run.timezone,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    ).model_dump(mode="json", by_alias=True)


def _metric_versions(db: Session, run: Run) -> list[dict[str, Any]]:
    """List the metric definition versions the run's measurements were written with."""
    rows = (
        db.query(MeasurementType.code, Measurement.measurement_type_version)
        .select_from(Measurement)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .filter(Measurement.run_id == run.id)
        .distinct()
        .all()
    )
    return [
        {"metric_code": code, "metric_version": version}
        for code, version in sorted(rows, key=lambda row: (str(row[0]), str(row[1])))
    ]


def _timeseries_rows(db: Session, actor: Principal, run: Run) -> Iterator[tuple[Any, ...]]:
    """Stream every curated measurement of the run at full resolution."""
    query = (
        scope_workspace_query(
            db.query(Measurement, MeasurementType),
            Measurement.workspace_id,
            actor,
        )
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .filter(Measurement.run_id == run.id)
        .order_by(metric_code_expression(), Measurement.time_hours)
        .yield_per(ROW_BATCH)
    )
    for row in query:
        measurement, _ = split_measurement_type_row(row)
        identity = measurement_metric_identity(row)
        value = (
            measurement.value_numeric
            if measurement.value_numeric is not None
            else measurement.value_text
        )
        yield (
            measurement.time_hours,
            identity.variable_name,
            identity.variable_display_name,
            identity.unit,
            value,
            measurement.quality,
        )


def _assay_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    """Stream the run's offline assay results with sample and metric identity."""
    query = (
        db.query(AssayResult, Sample, MeasurementType, Unit)
        .join(Sample, AssayResult.sample_id == Sample.id)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .filter(AssayResult.run_id == run.id)
        .order_by(Sample.sample_code, MeasurementType.code, AssayResult.id)
        .yield_per(ROW_BATCH)
    )
    for result, sample, metric, unit in query:
        value = result.value_numeric if result.value_numeric is not None else result.value_text
        yield (
            sample.sample_code,
            sample.sample_time_hours,
            sample.sample_ts_utc,
            metric.code,
            metric.name,
            unit.symbol if unit is not None else None,
            value,
            result.quality,
            result.method,
            result.dilution_factor,
        )


def _event_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    """Stream the run's events in chronological order."""
    query = (
        db.query(RunEvent)
        .filter(RunEvent.run_id == run.id)
        .order_by(RunEvent.event_ts_utc.asc().nullsfirst(), RunEvent.created_at.asc())
        .yield_per(ROW_BATCH)
    )
    for event in query:
        yield (
            event.id,
            event.event_type,
            event.event_ts_utc,
            event.event_ts_raw,
            event.time_source,
            event.timezone,
            event.description,
            event.created_at,
            event.created_by,
        )


def _phase_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    """Stream the run's process phases with their interval anchors."""
    query = (
        db.query(ProcessPhase)
        .filter(ProcessPhase.run_id == run.id)
        .order_by(
            ProcessPhase.start_time_hours.asc().nullsfirst(),
            ProcessPhase.start_ts_utc.asc().nullsfirst(),
            ProcessPhase.created_at.asc(),
        )
        .yield_per(ROW_BATCH)
    )
    for phase in query:
        yield (
            phase.id,
            phase.phase_type,
            phase.start_event_id,
            phase.end_event_id,
            phase.start_ts_utc,
            phase.end_ts_utc,
            phase.start_time_hours,
            phase.end_time_hours,
            phase.description,
        )


def _curation_actions(db: Session, run: Run) -> Iterator[dict[str, Any]]:
    """Stream the curation ledger entries that touched this run."""
    query = (
        db.query(CurationAction)
        .filter(
            CurationAction.workspace_id == run.workspace_id,
            CurationAction.audit_target_metadata.contains({"run_ids": [str(run.id)]}),
        )
        .order_by(CurationAction.created_at, CurationAction.id)
        .yield_per(ROW_BATCH)
    )
    for action in query:
        yield {field: getattr(action, field) for field in CURATION_ACTION_FIELDS}


def _audit_rows(db: Session, run: Run) -> Iterator[dict[str, Any]]:
    """Stream workspace audit rows that name this run as target or subject."""
    run_id = str(run.id)
    query = (
        db.query(AuditLog)
        .filter(
            AuditLog.workspace_id == run.workspace_id,
            AuditLog.hash_version == 2,
            or_(
                AuditLog.target_id == run_id,
                AuditLog.before_json["run_id"].astext == run_id,
                AuditLog.after_json["run_id"].astext == run_id,
            ),
        )
        .order_by(AuditLog.event_time, AuditLog.id)
        .yield_per(ROW_BATCH)
    )
    for log in query:
        payload = audit_log_export_payload(log)
        yield {field: payload[field] for field in AUDIT_EXPORT_FIELDS}


def _uploaded_files(db: Session, run: Run) -> list[UploadedFile]:
    """Load the durable uploads recorded against the run's data sources."""
    return (
        db.query(UploadedFile)
        .join(DataSource, DataSource.uploaded_file_id == UploadedFile.id)
        .filter(DataSource.run_id == run.id)
        .order_by(UploadedFile.created_at, UploadedFile.id)
        .all()
    )


def _resolve_sources(db: Session, run: Run) -> _SourceSelection:
    """Split the run's uploads into what is on disk and what is not."""
    included: list[_Source] = []
    omitted: list[dict[str, str]] = []
    used: set[str] = set()
    for uploaded in _uploaded_files(db, run):
        path = _stored_path(uploaded)
        if path is None:
            reason = NO_SOURCE_PATH if not uploaded.file_path else MISSING_SOURCE_FILE
            omitted.append({"filename": uploaded.filename, "reason": reason})
            continue
        filename = Path(uploaded.filename).name or "source"
        included.append(
            _Source(
                member=f"{SOURCES_PREFIX}{_unique_member(used, filename)}",
                filename=uploaded.filename,
                path=path,
            )
        )
    return _SourceSelection(included=included, omitted=omitted)


def _stored_path(uploaded: UploadedFile) -> Path | None:
    """Resolve one upload to an existing file inside the configured storage root."""
    if not uploaded.file_path:
        return None
    # Imported here, as the ingestion pipeline does, because the historical
    # absolute-path fallback lives with the upload endpoint.
    from app.api.endpoints.upload import resolve_upload_path

    try:
        path = resolve_upload_path(uploaded.file_path)
    except ValueError:
        return None
    return path if path.is_file() else None


def _unique_member(used: set[str], filename: str) -> str:
    """Keep same-named uploads distinguishable inside the archive."""
    candidate = filename
    suffix = 2
    while candidate in used:
        stem = Path(filename).stem
        candidate = f"{stem}-{suffix}{Path(filename).suffix}"
        suffix += 1
    used.add(candidate)
    return candidate
