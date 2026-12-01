"""Streamed run export bundle: one ZIP carrying a run's data and provenance."""

from __future__ import annotations

import io
import json
import logging
import re
import tempfile
import zipfile
from collections.abc import Buffer, Iterable, Iterator, Sequence, Sized
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import IO, Any, Literal, overload
from typing import cast as type_cast

import numpy as np
from sqlalchemy import ColumnElement, DateTime, String, and_, cast, false, func, or_, tuple_
from sqlalchemy.orm import InstrumentedAttribute, Query, Session, aliased
from sqlalchemy.orm.query import RowReturningQuery

from app.core.authorization import active_workspace
from app.core.clock import utc_now
from app.core.digests import Sha256Stream
from app.core.quality import QUALITY_VALUES
from app.db.database import ScientificReadUnavailable
from app.kernel.roles import role_at_least
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AssayResult,
    AuditLog,
    CurationAction,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.series import SERIES_REPRESENTATION, AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.acquisitions import source_cell_origin
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.channel_fetch import StoredChannel, fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.csv_safety import (
    ESCAPE_PREFIX,
    FORMULA_TRIGGERS,
    SafeCsvWriter,
)
from app.services.run_detail import run_detail_read
from app.services.scientific_catalog import (
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import run_assay_ineligibility_reason

logger = logging.getLogger(__name__)

BUNDLE_FORMAT_VERSION = 2
BUNDLE_MAX_BYTES = 64 * 1024 * 1024
BUNDLE_PREPARATION_SECONDS = 10

# Dict order is the manifest key order; archive write order is `iter_run_bundle`'s.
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

CHUNK_SIZE = 64 * 1024
ROW_BATCH = 1000

NOT_REQUESTED = "not requested"
AUDIT_REQUIRES_ADMIN = "requires an active workspace admin membership"
MISSING_SOURCE_FILE = "no stored file at the recorded path"
NO_SOURCE_PATH = "no durable path recorded for the upload"
UNSAFE_SOURCE_PATH = "recorded path resolves outside the upload storage root"
NO_DURABLE_UPLOAD = "data source has no retained upload"
AUDIT_SCOPE = (
    "workspace audit rows naming this run as target or subject; "
    "this is not the workspace's whole history"
)

TIMESERIES_HEADER = (
    "time_hours",
    "variable_code",
    "variable_display_name",
    "unit",
    "value",
    "quality",
    "acquisition_id",
    "series_id",
    "series_descriptor",
    "observation_origin",
    "ineligibility_reason",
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
    "acquisition_id",
    "series_id",
    "series_descriptor",
    "observation_origin",
    "ineligibility_reason",
    "reported_unit",
    "reported_value",
    "censoring",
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
    "target_identity",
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

    Never add a working ``seek``/``tell`` pair: ``zipfile`` would then patch
    headers whose bytes have already left for the client, producing a corrupt archive.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self.deadline = monotonic() + BUNDLE_PREPARATION_SECONDS
        self.compressed_bytes = 0
        self.member_bytes = 0

    def check(self) -> None:
        if monotonic() >= self.deadline:
            raise ScientificReadUnavailable()

    def consume_member(self, size: int) -> None:
        self.check()
        self.member_bytes += size
        if self.member_bytes > BUNDLE_MAX_BYTES:
            raise BundleTooLarge()

    def write(self, data: Any) -> int:
        """Buffer archive bytes until the caller drains them."""
        self.check()
        self.compressed_bytes += len(data)
        if self.compressed_bytes > BUNDLE_MAX_BYTES:
            raise BundleTooLarge()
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


class BundleTooLarge(Exception):
    """Prepared scientific export exceeds its bounded artifact allowance."""


class SourceChecksumMismatch(Exception):
    """Retained source bytes disagree with their persisted content identity."""


class _BudgetedMember(io.RawIOBase):
    def __init__(self, member: IO[bytes], budget: _ChunkedBuffer) -> None:
        self.member = member
        self.budget = budget

    def writable(self) -> bool:
        return True

    def write(self, data: Buffer) -> int:
        self.budget.consume_member(len(type_cast(Sized, data)))
        return self.member.write(data)

    def close(self) -> None:
        self.member.close()
        super().close()


class _BudgetedArchive(zipfile.ZipFile):
    def __init__(
        self,
        budget: _ChunkedBuffer,
        mode: Literal["r", "w", "x", "a"] = "r",
        compression: int = zipfile.ZIP_STORED,
        allowZip64: bool = True,
        compresslevel: int | None = None,
        *,
        strict_timestamps: bool = True,
        metadata_encoding: str | None = None,
    ) -> None:
        self.budget = budget
        super().__init__(
            type_cast(IO[bytes], budget),
            mode,
            compression,
            allowZip64,
            compresslevel,
            strict_timestamps=strict_timestamps,
            metadata_encoding=metadata_encoding,
        )

    def open(
        self,
        name: str | zipfile.ZipInfo,
        mode: Literal["r", "w"] = "r",
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        member = super().open(name, mode, pwd, force_zip64=force_zip64)
        return type_cast(IO[bytes], _BudgetedMember(member, self.budget)) if mode == "w" else member


def prepare_run_bundle(db: Session, actor: Principal, run: Run, include: frozenset[str]) -> Path:
    """Finish a private bounded artifact before the snapshot transaction is released."""
    stored = tempfile.NamedTemporaryFile(prefix="fermplot-run-", suffix=".zip", delete=False)
    path = Path(stored.name)
    try:
        with stored:
            for chunk in iter_run_bundle(db, actor, run, include):
                stored.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


@dataclass(frozen=True)
class _Source:
    """One durable upload selected for the ``sources/`` bundle directory."""

    member: str
    filename: str
    data_source_id: str
    path: Path
    checksum: str | None


@dataclass(frozen=True)
class _SourceSelection:
    """Uploads the bundle carries, and the ones it cannot, with reasons."""

    included: list[_Source]
    omitted: list[dict[str, str]]


def parse_bundle_components(include: str) -> frozenset[str]:
    """Parse the comma-separated ``include`` query value into known bundle components.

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
    """Prepare archive chunks inside the caller's scientific read snapshot."""
    buffer = _ChunkedBuffer()
    audit_included = "audit" in include and _is_workspace_admin(actor)
    sources = (
        _resolve_sources(db, run)
        if "sources" in include
        else _SourceSelection(included=[], omitted=[])
    )
    buffer.check()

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
        logger.exception(
            "Run export bundle preparation failed",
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
    with _BudgetedArchive(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        _write_json(
            archive,
            MANIFEST_MEMBER,
            _manifest(db, run, include, sources=sources, audit_included=audit_included),
        )
        yield from _drain(buffer)

        if "metadata" in include:
            _write_json(
                archive,
                "run.json",
                run_detail_read(db, run).model_dump(mode="json", by_alias=True),
            )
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
    """Report whether the actor holds at least admin in the resolved workspace context."""
    workspace = actor.active_workspace
    return workspace is not None and role_at_least(workspace.role, "admin")


def _drain(buffer: _ChunkedBuffer) -> Iterator[bytes]:
    """Yield buffered archive bytes once a full chunk has accumulated."""
    if buffer.pending >= CHUNK_SIZE:
        yield buffer.take()


def _write_json(archive: zipfile.ZipFile, member: str, payload: Any) -> None:
    """Write one small JSON member whose payload is already in memory."""
    archive.writestr(member, json.dumps(payload, indent=2, default=str))


def _open_text(archive: zipfile.ZipFile, member: str) -> io.TextIOWrapper:
    """Open a text-mode writer for one archive member."""
    # force_zip64: the sink is unseekable, so without it a member over 2 GiB
    # aborts after gigabytes have shipped.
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
    digest = Sha256Stream()
    with (
        archive.open(source.member, "w", force_zip64=True) as member,
        source.path.open("rb") as stored,
    ):
        while chunk := stored.read(CHUNK_SIZE):
            digest.update(chunk)
            member.write(chunk)
            yield from _drain(buffer)
    if source.checksum is not None and digest.hexdigest() != source.checksum:
        raise SourceChecksumMismatch()
    yield from _drain(buffer)


def _manifest(
    db: Session,
    run: Run,
    include: frozenset[str],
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
                    {
                        "member": source.member,
                        "filename": source.filename,
                        "data_source_id": source.data_source_id,
                        "checksum_sha256": source.checksum,
                        "integrity": "verified_sha256" if source.checksum else "unverified_source",
                    }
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
        "dataset_protocol": "scientific-dataset-v2",
        "series_representation": SERIES_REPRESENTATION,
        "data_revision": str(run.data_revision),
        "catalog_fingerprint": scientific_catalog_fingerprint(db),
        "selection": {
            "components": sorted(include),
            "qualities": list(QUALITY_VALUES),
            "resolution": "full",
            "frame": "run_relative",
            "ineligible_values": "withheld",
        },
        "generated_at": utc_now().isoformat(),
        "run": {"id": str(run.id), "name": run.name},
        "csv_formula_escaping": {
            "prefix": ESCAPE_PREFIX,
            "triggers": sorted(FORMULA_TRIGGERS),
            "leading_spaces_ignored": True,
            "plain_numbers_exempt": True,
        },
        "components": components,
    }
    if "assays" in include:
        manifest["assay_projection_count"] = (
            db.query(AssayResult)
            .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
            .filter(AssayResult.run_id == run.id, _assay_projection())
            .count()
        )
    if "timeseries" in include:
        manifest["metric_versions"] = _metric_versions(db, run)
    return manifest


def _channel_metrics(db: Session, run: Run) -> list[tuple[str, int | None]]:
    """List the metric codes and versions of the run's channel rows, ordered by code."""
    return [
        (code, version)
        for code, version in db.query(
            MeasurementType.code, MeasurementChannel.measurement_type_version
        )
        .select_from(MeasurementChannel)
        .join(MeasurementType, MeasurementChannel.measurement_type_id == MeasurementType.id)
        .filter(MeasurementChannel.run_id == run.id)
        .distinct()
        .order_by(MeasurementType.code, MeasurementChannel.measurement_type_version)
    ]


def _metric_versions(db: Session, run: Run) -> list[dict[str, Any]]:
    """List the metric definition versions the run's measurements were written with."""
    return [
        {"metric_code": code, "metric_version": version}
        for code, version in sorted(
            _channel_metrics(db, run), key=lambda row: (str(row[0]), str(row[1]))
        )
    ]


def _timeseries_rows(db: Session, actor: Principal, run: Run) -> Iterator[tuple[Any, ...]]:
    """Export full native series with origin identity and explicit eligibility.

    Channel rows are fetched one metric at a time, so memory holds one metric's points.
    """
    catalog = scientific_catalog_fingerprint(db)
    unit_fingerprints = unit_evidence_fingerprints(db)
    workspace_id = active_workspace(actor).id
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )
    for code in dict.fromkeys(code for code, _ in _channel_metrics(db, run)):
        channels = fetch_stored_channels(db, workspace_id, run_ids=[run.id], metric_codes=[code])
        yield from _metric_rows(channels, unit_fingerprints, catalog, view)


def _metric_rows(
    channels: list[StoredChannel],
    unit_fingerprints: dict[str, str],
    catalog: str,
    view: SeriesView,
) -> Iterator[tuple[Any, ...]]:
    """Yield one metric's points ordered by acquisition, time, data source, row and column."""
    if not channels:
        return
    sizes = [stored.row_index.size for stored in channels]
    owner = np.repeat(np.arange(len(channels), dtype=np.intp), sizes)
    position = np.concatenate([np.arange(size, dtype=np.intp) for size in sizes])
    acquisitions = sorted({stored.channel.acquisition_id for stored in channels})
    sources = sorted({str(stored.channel.data_source_id) for stored in channels})
    columns = sorted({stored.channel.column_name for stored in channels})
    rank = np.array(
        [
            (
                acquisitions.index(stored.channel.acquisition_id),
                sources.index(str(stored.channel.data_source_id)),
                columns.index(stored.channel.column_name),
            )
            for stored in channels
        ],
        dtype=np.intp,
    )[owner]
    order = np.lexsort(
        (
            rank[:, 2],
            np.concatenate([stored.row_index for stored in channels]),
            rank[:, 1],
            np.concatenate([stored.time_hours for stored in channels]),
            rank[:, 0],
        )
    )
    reasons = [point_reasons(stored, unit_fingerprints) for stored in channels]
    series = [_channel_columns(stored, catalog, view) for stored in channels]
    for index, place in zip(owner[order].tolist(), position[order].tolist(), strict=True):
        stored = channels[index]
        channel = stored.channel
        reason = reasons[index][place]
        display_name, series_id, descriptor = series[index]
        yield (
            float(stored.time_hours[place]),
            stored.metric_code,
            display_name,
            stored.unit,
            float(stored.value[place]) if reason is None else None,
            CHANNEL_QUALITY_CODES[int(stored.quality[place])],
            channel.acquisition_id,
            series_id,
            descriptor,
            json.dumps(
                source_cell_origin(
                    channel.data_source_id, int(stored.row_index[place]), channel.column_name
                ),
                sort_keys=True,
            ),
            reason,
        )


def _channel_columns(stored: StoredChannel, catalog: str, view: SeriesView) -> tuple[str, str, str]:
    """Return the display name, series id and descriptor every point of a channel shares."""
    channel = stored.channel
    descriptor = SeriesDescriptor(
        acquisition=AcquisitionRead.model_validate(stored.acquisition),
        metric_id=channel.measurement_type_id,
        metric_version=channel.measurement_type_version,
        unit_id=channel.unit_id,
        unit_symbol=stored.unit,
        method=stored.method,
        basis=stored.basis,
        catalog_fingerprint=catalog,
        view=view,
    )
    return (
        channel.variable_display_name or stored.metric_name or stored.metric_code,
        descriptor.series_id(),
        descriptor.model_dump_json(),
    )


type _KeysetColumn = ColumnElement[object] | InstrumentedAttribute[object]


@overload
def _keyset_rows[Columns: tuple[object, ...]](
    query: RowReturningQuery[Columns],
    *keys: _KeysetColumn,
) -> Iterator[Columns]: ...


@overload
def _keyset_rows[Model: RunEvent | ProcessPhase | CurationAction | AuditLog](
    query: Query[Model],
    *keys: _KeysetColumn,
) -> Iterator[Model]: ...


def _keyset_rows(
    query: Query[RunEvent | ProcessPhase | CurationAction | AuditLog]
    | RowReturningQuery[tuple[object, ...]],
    *keys: _KeysetColumn,
) -> Iterator[RunEvent | ProcessPhase | CurationAction | AuditLog | tuple[object, ...]]:
    single = query.is_single_entity
    # Text transport preserves PostgreSQL timestamp infinities outside Python's datetime range.
    columns = [cast(key, String) if isinstance(key.type, DateTime) else key for key in keys]
    ordered = query.add_columns(*columns).order_by(None).order_by(*keys)
    cursor = None
    while True:
        page = ordered if cursor is None else ordered.filter(tuple_(*keys) > tuple_(*cursor))
        rows = page.limit(ROW_BATCH).all()
        if not rows:
            return
        for row in rows:
            yield row[0] if single else row[: -len(keys)]
        if len(rows) < ROW_BATCH:
            return
        cursor = [
            cast(value, key.type) for key, value in zip(keys, rows[-1][-len(keys) :], strict=True)
        ]


def _assay_projection() -> ColumnElement[bool]:
    return or_(
        AssayResult.measurement_id.isnot(None),
        and_(
            Acquisition.source_kind == "timeseries",
            AssayResult.observation_origin["kind"].astext == "source_cell",
        ),
    )


def _assay_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    """Export each standalone assay once, retaining reported values beside admitted science."""
    catalog = scientific_catalog_fingerprint(db)
    reason = run_assay_ineligibility_reason(
        AssayResult, MeasurementType, unit_fingerprints=unit_evidence_fingerprints(db)
    )
    canonical = aliased(Unit)
    target_unit = func.coalesce(AssayResult.canonical_unit_id, MeasurementType.default_unit_id)
    query = (
        db.query(
            AssayResult,
            Sample,
            MeasurementType,
            Unit,
            canonical,
            Acquisition,
            reason.label("ineligibility_reason"),
        )
        .join(Sample, AssayResult.sample_id == Sample.id)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .outerjoin(canonical, target_unit == canonical.id)
        .outerjoin(Acquisition, AssayResult.acquisition_id == Acquisition.id)
        .filter(AssayResult.run_id == run.id, ~func.coalesce(_assay_projection(), false()))
    )
    view = SeriesView(
        frame="run_relative", run_origin_ts_utc=run.origin_ts_utc, run_origin_kind=run.origin_kind
    )
    for result, sample, metric, reported_unit, canonical_unit, acquisition, reason in _keyset_rows(
        query,
        func.coalesce(Sample.sample_time_hours, float("-inf")),
        Sample.sample_code,
        MeasurementType.code,
        AssayResult.id,
    ):
        descriptor = None
        if acquisition is not None:
            descriptor = SeriesDescriptor(
                acquisition=AcquisitionRead.model_validate(acquisition),
                metric_id=metric.id,
                metric_version=result.measurement_type_version,
                unit_id=canonical_unit.id if canonical_unit else None,
                unit_symbol=canonical_unit.symbol if canonical_unit else None,
                method=result.method or metric.method,
                basis=metric.basis,
                catalog_fingerprint=catalog,
                view=view,
            )
        yield (
            sample.sample_code,
            sample.sample_time_hours,
            sample.sample_ts_utc,
            metric.code,
            metric.name,
            canonical_unit.symbol if canonical_unit else None,
            result.canonical_value_numeric if reason is None else None,
            result.quality,
            result.method,
            result.dilution_factor,
            result.acquisition_id,
            descriptor.series_id() if descriptor else None,
            descriptor.model_dump_json() if descriptor else None,
            json.dumps(result.observation_origin, sort_keys=True),
            reason,
            reported_unit.symbol if reported_unit else None,
            result.value_numeric if result.value_numeric is not None else result.value_text,
            result.censoring,
        )


def _event_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    """Stream the run's events in chronological order."""
    query = db.query(RunEvent).filter(RunEvent.run_id == run.id)
    for event in _keyset_rows(
        query,
        func.coalesce(RunEvent.event_ts_utc, cast("-infinity", RunEvent.event_ts_utc.type)),
        RunEvent.created_at,
        RunEvent.id,
    ):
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
    query = db.query(ProcessPhase).filter(ProcessPhase.run_id == run.id)
    for phase in _keyset_rows(
        query,
        func.coalesce(ProcessPhase.start_time_hours, float("-inf")),
        func.coalesce(ProcessPhase.start_ts_utc, cast("-infinity", ProcessPhase.start_ts_utc.type)),
        ProcessPhase.created_at,
        ProcessPhase.id,
    ):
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
    query = db.query(CurationAction).filter(
        CurationAction.workspace_id == run.workspace_id,
        CurationAction.audit_target_metadata.contains({"run_ids": [str(run.id)]}),
    )
    for action in _keyset_rows(query, CurationAction.created_at, CurationAction.id):
        yield {field: getattr(action, field) for field in CURATION_ACTION_FIELDS}


def _audit_rows(db: Session, run: Run) -> Iterator[dict[str, Any]]:
    """Stream workspace audit rows that name this run as target or subject."""
    run_id = str(run.id)
    query = db.query(AuditLog).filter(
        AuditLog.workspace_id == run.workspace_id,
        or_(
            AuditLog.target_id == run_id,
            AuditLog.before_json["run_id"].astext == run_id,
            AuditLog.after_json["run_id"].astext == run_id,
        ),
    )
    for log in _keyset_rows(query, AuditLog.event_time, AuditLog.id):
        payload = audit_log_export_payload(log)
        yield {field: payload[field] for field in AUDIT_EXPORT_FIELDS}


def _data_source_uploads(
    db: Session,
    run: Run,
) -> list[tuple[DataSource, UploadedFile | None]]:
    """Load the run's data sources outer-joined to their upload, so sources without one show."""
    return [
        (source, upload)
        for source, upload in db.query(DataSource, UploadedFile)
        .outerjoin(UploadedFile, DataSource.uploaded_file_id == UploadedFile.id)
        .filter(DataSource.run_id == run.id)
        .order_by(DataSource.created_at, DataSource.id)
    ]


def _resolve_sources(db: Session, run: Run) -> _SourceSelection:
    """Split the run's data sources into files the bundle carries and reasons."""
    included: list[_Source] = []
    omitted: list[dict[str, str]] = []
    used: set[str] = set()
    for data_source, uploaded in _data_source_uploads(db, run):
        path, reason = _source_status(uploaded)
        if uploaded is None or path is None:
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
                data_source_id=str(data_source.id),
                path=path,
                checksum=data_source.checksum,
            )
        )
    return _SourceSelection(included=included, omitted=omitted)


def _source_status(uploaded: UploadedFile | None) -> tuple[Path | None, str | None]:
    """Resolve one upload to a readable file, or say why it cannot travel."""
    if uploaded is None:
        return None, NO_DURABLE_UPLOAD
    if not uploaded.file_path:
        return None, NO_SOURCE_PATH
    # Local import keeps this service off the endpoint import path.
    from app.api.endpoints.upload import resolve_upload_path

    try:
        path = resolve_upload_path(uploaded.file_path)
    except ValueError:
        # ValueError here is a storage-root escape, not a deleted file.
        return None, UNSAFE_SOURCE_PATH
    if not path.is_file():
        return None, MISSING_SOURCE_FILE
    return path, None


def _unique_member(used: set[str], filename: str) -> str:
    """Build one safe, unique archive member name for an upload.

    Directories before a ``/`` are dropped and backslashes are replaced: some
    extractors read a backslash as a path separator and would write outside the
    extraction directory.
    """
    base = _CONTROL_OR_SEPARATOR.sub("_", Path(filename).name) or "source"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{Path(base).stem}-{suffix}{Path(base).suffix}"
        suffix += 1
    used.add(candidate)
    return candidate
