"""Streamed run export bundle: one ZIP carrying a run's data and provenance."""

from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.authorization import WORKSPACE_ROLE_LEVEL, scope_workspace_query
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
from app.services.csv_safety import (
    ESCAPE_PREFIX,
    FORMULA_TRIGGERS,
    SafeCsvWriter,
)

logger = logging.getLogger(__name__)

BUNDLE_FORMAT_VERSION = 1

# Members each component contributes; `sources` resolves its members per run.
# This dict fixes the manifest key order — archive write order is the sequence in
# `iter_run_bundle`.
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

# Hand the client a chunk once this much compressed archive has accumulated, so
# the archive side of the export stays bounded however large the run is.
CHUNK_SIZE = 64 * 1024
# Rows per server-side fetch: this is what keeps the *query* side bounded too.
ROW_BATCH = 1000

NOT_REQUESTED = "not requested"
AUDIT_REQUIRES_ADMIN = "requires an active workspace admin membership"
MISSING_SOURCE_FILE = "no stored file at the recorded path"
NO_SOURCE_PATH = "no durable path recorded for the upload"
UNSAFE_SOURCE_PATH = "recorded path resolves outside the upload storage root"
NO_DURABLE_UPLOAD = "data source has no retained upload"
AUDIT_SCOPE = (
    "workspace audit rows (hash version 2) naming this run as target or subject; "
    "pre-v2 rows are excluded, so this is not the workspace's whole history"
)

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
_CONTROL_OR_SEPARATOR = re.compile(r"[\\\x00-\x1f\x7f]")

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
    streamed as it is produced. Never give this class a working ``seek``/``tell``
    pair — ``zipfile`` would go back to patching headers whose bytes have already
    left for the client, silently producing a corrupt archive.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def writable(self) -> bool:
        """Declare the truth for anything that introspects the sink."""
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


def parse_bundle_components(include: str) -> frozenset[str]:
    """Parse the ``include`` query value into known bundle components.

    Args:
        include: Comma-separated component names.

    Returns:
        The requested components, frozen so the archive cannot change shape
        while it streams.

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
    return frozenset(requested)


def bundle_filename(run: Run) -> str:
    """Build the attachment filename for one run bundle."""
    slug = re.sub(r"[^a-z0-9]+", "-", (run.name or "").lower()).strip("-") or "run"
    return f"{slug[:60]}-{str(run.id)[:8]}.zip"


def iter_run_bundle(
    db: Session,
    actor: Principal,
    run: Run,
    include: frozenset[str],
) -> Iterator[bytes]:
    """Yield a ZIP bundle of one run without buffering the whole archive.

    Every query runs while the response streams, so the session must stay open
    for the whole iteration; FastAPI's dependency exit stack closes after the
    body is sent, which is what makes ``get_db`` safe here.

    Args:
        db: Session for the already-guarded run. Child reads are constrained by
            ``run_id`` or by the run's own ``workspace_id``; measurements are
            additionally scoped through ``scope_workspace_query``.
        actor: Principal whose workspace role gates the audit member and scopes
            the measurement read.
        run: Run resolved through the workspace guard.
        include: Components to write, from ``parse_bundle_components``.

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

    try:
        yield from _iter_members(
            db,
            actor,
            run,
            include,
            buffer=buffer,
            sources=sources,
            audit_included=audit_included,
        )
    except Exception:
        # The status line went out with the first chunk, so a failure here
        # reaches the client only as a truncated archive. Leave a server-side
        # trace naming the run before it does.
        logger.exception(
            "Run export bundle failed mid-stream",
            extra={"run_id": str(run.id), "actor": actor.display_name},
        )
        raise


def _iter_members(
    db: Session,
    actor: Principal,
    run: Run,
    include: frozenset[str],
    *,
    buffer: _ChunkedBuffer,
    sources: _SourceSelection,
    audit_included: bool,
) -> Iterator[bytes]:
    """Write every requested member into one streamed archive."""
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
    """Report whether the actor holds at least admin where it is acting.

    Read from the resolved workspace context, so a dormant enforcement rollout
    withholds the audit member rather than handing it to everyone.
    """
    workspace = actor.active_workspace
    if workspace is None:
        return False
    return WORKSPACE_ROLE_LEVEL.get(workspace.role, -1) >= WORKSPACE_ROLE_LEVEL["admin"]


def _drain(buffer: _ChunkedBuffer) -> Iterator[bytes]:
    """Yield buffered archive bytes once a full chunk has accumulated."""
    if buffer.pending >= CHUNK_SIZE:
        yield buffer.take()


def _write_json(archive: zipfile.ZipFile, member: str, payload: Any) -> None:
    """Write one small JSON member whose payload is already in memory."""
    archive.writestr(member, json.dumps(payload, indent=2, default=str))


def _open_text(archive: zipfile.ZipFile, member: str) -> io.TextIOWrapper:
    """Open a text-mode writer for one archive member."""
    # force_zip64: on an unseekable sink zipfile cannot learn the size up front,
    # so without this a member over 2 GiB aborts after gigabytes have shipped.
    return io.TextIOWrapper(
        archive.open(member, "w", force_zip64=True),
        encoding="utf-8",
        newline="",
        write_through=True,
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
    with (
        archive.open(source.member, "w", force_zip64=True) as member,
        source.path.open("rb") as stored,
    ):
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
                "members": [
                    {"member": source.member, "filename": source.filename}
                    for source in sources.included
                ],
                "omitted": sources.omitted,
            }
        elif component == "audit":
            components[component] = {
                "included": True,
                "members": list(members),
                "scope": AUDIT_SCOPE,
            }
        else:
            components[component] = {"included": True, "members": list(members)}

    manifest: dict[str, Any] = {
        "bundle_format_version": BUNDLE_FORMAT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run": {"id": str(run.id), "name": run.name},
        # Derived, not restated: the rule below is the one the writer applies.
        "csv_formula_escaping": {
            "prefix": ESCAPE_PREFIX,
            "triggers": sorted(FORMULA_TRIGGERS),
            "leading_spaces_ignored": True,
            "plain_numbers_exempt": True,
        },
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
    warned = False
    for row in query:
        measurement, _ = split_measurement_type_row(row)
        identity = measurement_metric_identity(row)
        if identity.used_metadata_fallback and not warned:
            # Once per bundle: a million legacy rows must not become a million lines.
            warned = True
            logger.warning(
                "Run export used legacy metadata metric identity",
                extra={
                    "run_id": str(run.id),
                    "measurement_id": str(getattr(measurement, "id", "")),
                    "variable_name": identity.variable_name,
                },
            )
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
            # Mirrors the workspace audit read: pre-v2 rows predate workspace-scoped
            # hashing, so audit.jsonl is a scoped subset (said so in the manifest).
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


def _data_source_uploads(
    db: Session,
    run: Run,
) -> list[tuple[DataSource, UploadedFile | None]]:
    """Load the run's data sources with their retained upload, if any.

    Outer-joined on purpose: a source ingested without an upload, or one whose
    upload row was purged, must appear as an omission rather than vanish.
    """
    return (
        db.query(DataSource, UploadedFile)
        .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id)
        .filter(DataSource.run_id == run.id)
        .order_by(DataSource.created_at, DataSource.id)
        .all()
    )


def _resolve_sources(db: Session, run: Run) -> _SourceSelection:
    """Split the run's data sources into files the bundle carries and reasons."""
    included: list[_Source] = []
    omitted: list[dict[str, str]] = []
    used: set[str] = set()
    for data_source, uploaded in _data_source_uploads(db, run):
        path, reason = _source_status(uploaded)
        if path is None:
            omitted.append(
                {
                    "filename": uploaded.filename if uploaded is not None else "",
                    "data_source_id": str(data_source.id),
                    "source_type": data_source.source_type,
                    "reason": reason or NO_DURABLE_UPLOAD,
                }
            )
            logger.warning(
                "Run export omitted a source file",
                extra={
                    "run_id": str(run.id),
                    "data_source_id": str(data_source.id),
                    "reason": reason or NO_DURABLE_UPLOAD,
                },
            )
            continue
        included.append(
            _Source(
                member=f"{SOURCES_PREFIX}{_unique_member(used, uploaded.filename)}",
                filename=uploaded.filename,
                path=path,
            )
        )
    return _SourceSelection(included=included, omitted=omitted)


def _source_status(uploaded: UploadedFile | None) -> tuple[Path | None, str | None]:
    """Resolve one upload to a readable file, or say why it cannot travel.

    Honours the historical rows that stored an absolute path, which is why the
    resolution helper is the upload endpoint's rather than the storage service's.
    """
    if uploaded is None:
        return None, NO_DURABLE_UPLOAD
    if not uploaded.file_path:
        return None, NO_SOURCE_PATH
    # Imported here, as the ingestion pipeline does, to keep this service off the
    # endpoint import path.
    from app.api.endpoints.upload import resolve_upload_path

    try:
        path = resolve_upload_path(uploaded.file_path)
    except ValueError:
        # The only ValueError this raises is a storage-root escape, which is a
        # different fact from a deleted file and must not be reported as one.
        return None, UNSAFE_SOURCE_PATH
    if not path.is_file():
        return None, MISSING_SOURCE_FILE
    return path, None


def _unique_member(used: set[str], filename: str) -> str:
    """Build one safe, unique archive member name for an upload.

    ``Path().name`` strips POSIX separators only, so backslashes and control
    characters are replaced here: some extractors read a backslash as a path
    separator and would write outside the extraction directory.
    """
    base = _CONTROL_OR_SEPARATOR.sub("_", Path(filename).name) or "source"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{Path(base).stem}-{suffix}{Path(base).suffix}"
        suffix += 1
    used.add(candidate)
    return candidate
