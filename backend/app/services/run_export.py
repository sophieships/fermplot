from __future__ import annotations

import io
import json
import logging
import re
import tempfile
import zipfile
from collections.abc import Buffer, Iterable, Iterator, Sequence, Sized
from pathlib import Path
from time import monotonic
from typing import IO, Any, Literal, overload
from typing import cast as type_cast
from uuid import UUID

from sqlalchemy import ColumnElement, DateTime, String, and_, cast, false, func, or_, select, tuple_
from sqlalchemy.orm import InstrumentedAttribute, Query, Session, aliased, undefer
from sqlalchemy.orm.query import RowReturningQuery

from app.core.clock import utc_now
from app.core.digests import ASCII_SPACED, Sha256Stream, canonical_bytes
from app.core.quality import QUALITY_VALUES
from app.db.database import ScientificReadUnavailable
from app.kernel.roles import role_at_least
from app.models.domain import (
    Acquisition,
    AssayResult,
    AuditLog,
    CurationAction,
    DataSource,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.models.run_events import event_order
from app.portable.fermplot.workspace_bundle_models import (
    ASSAYS_HEADER,
    EVENTS_HEADER,
    MANIFEST_MEMBER,
    PHASES_HEADER,
    RUN_BUNDLE_FORMAT_VERSION,
    SAMPLES_HEADER,
)
from app.schemas.auth import Principal
from app.schemas.series import SERIES_REPRESENTATION, AcquisitionRead, SeriesDescriptor, SeriesView
from app.services.audit import AUDIT_EXPORT_FIELDS, audit_log_export_payload
from app.services.csv_safety import (
    ESCAPE_PREFIX,
    FORMULA_TRIGGERS,
    SafeCsvWriter,
)
from app.services.notes import export_notes
from app.services.run_detail import export_run_detail
from app.services.run_export_sources import (
    Source,
    SourceSelection,
    curation_action_in_scope,
    delegated_allowed_run_ids,
    resolve_sources,
)
from app.services.run_export_timeseries import (
    SERIES_HEADER,
    TIMESERIES_HEADER,
    iter_timeseries_batches,
    metric_versions,
)
from app.services.run_quantities import read_quantities
from app.services.scientific_catalog import (
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import run_assay_ineligibility_reason

logger = logging.getLogger(__name__)

BUNDLE_FORMAT_VERSION = RUN_BUNDLE_FORMAT_VERSION
BUNDLE_MAX_BYTES = 64 * 1024 * 1024
BUNDLE_PREPARATION_SECONDS = 10

# Dict order sets manifest keys and DEFAULT_COMPONENTS; _iter_members sets ZIP member order.
COMPONENT_MEMBERS: dict[str, tuple[str, ...]] = {
    "metadata": ("run.json", "curation_actions.json"),
    "timeseries": ("series.csv", "timeseries.csv"),
    "assays": ("samples.csv", "assays.csv"),
    "events": ("events.csv",),
    "phases": ("phases.csv",),
    "sources": (),
    "audit": ("audit.jsonl",),
}
BUNDLE_COMPONENTS: tuple[str, ...] = tuple(COMPONENT_MEMBERS)
DEFAULT_COMPONENTS = ",".join(BUNDLE_COMPONENTS)

CHUNK_SIZE = 64 * 1024
ROW_BATCH = 1000

NOT_REQUESTED = "not requested"
AUDIT_REQUIRES_ADMIN = "requires an active workspace admin membership"
AUDIT_SCOPE = (
    "workspace audit rows naming this run as target or subject; "
    "this is not the workspace's whole history"
)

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
    """Unseekable byte sink for streaming ZIP output.

    Never implement ``seek``/``tell``: ``zipfile`` would back-patch headers already
    drained to the caller and corrupt the archive.
    """

    def __init__(
        self,
        *,
        max_bytes: int | None = None,
        preparation_seconds: float | None = None,
    ) -> None:
        self._buffer = bytearray()
        self.max_bytes = BUNDLE_MAX_BYTES if max_bytes is None else max_bytes
        seconds = BUNDLE_PREPARATION_SECONDS if preparation_seconds is None else preparation_seconds
        self.deadline = monotonic() + seconds
        self.compressed_bytes = 0
        self.member_bytes = 0

    def check(self) -> None:
        if monotonic() >= self.deadline:
            raise ScientificReadUnavailable()

    def consume_member(self, size: int) -> None:
        self.check()
        self.member_bytes += size
        if self.member_bytes > self.max_bytes:
            raise BundleTooLarge()

    def write(self, data: Any) -> int:
        self.check()
        self.compressed_bytes += len(data)
        if self.compressed_bytes > self.max_bytes:
            raise BundleTooLarge()
        self._buffer += data
        return len(data)

    @property
    def pending(self) -> int:
        return len(self._buffer)

    def take(self) -> bytes:
        chunk = bytes(self._buffer)
        del self._buffer[:]
        return chunk


class BundleTooLarge(Exception):
    """Raised when an export bundle exceeds BUNDLE_MAX_BYTES."""


class SourceChecksumMismatch(Exception):
    """Raised when retained source bytes do not match their stored SHA-256."""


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
    """Write a bounded run export ZIP to a temp file inside the snapshot; caller unlinks it."""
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
    slug = re.sub(r"[^a-z0-9]+", "-", (run.name or "").lower()).strip("-") or "run"
    return f"{slug[:60]}-{str(run.id)[:8]}.zip"


def iter_run_bundle(
    db: Session,
    actor: Principal,
    run: Run,
    include: frozenset[str],
) -> Iterator[bytes]:
    """Stream run export ZIP chunks inside the caller's scientific read snapshot.

    Raises:
        BundleTooLarge: Compressed or uncompressed member bytes exceed ``BUNDLE_MAX_BYTES``.
        ScientificReadUnavailable: Preparation exceeded ``BUNDLE_PREPARATION_SECONDS``.
        SourceChecksumMismatch: A retained source file's bytes disagree with its checksum.
    """
    buffer = _ChunkedBuffer()
    audit_included = "audit" in include and _is_workspace_admin(actor)
    allowed_run_ids = delegated_allowed_run_ids(actor)
    sources = resolve_sources(
        db, run, allowed_run_ids=allowed_run_ids, include_files="sources" in include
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
            allowed_run_ids=allowed_run_ids,
        )
    except Exception:
        logger.exception(
            "Run export bundle preparation failed",
            extra={"run_id": str(run.id), "actor": actor.display_name},
        )
        raise


def run_document(
    db: Session, actor: Principal, run: Run, *, catalog_fingerprint: str | None = None
) -> dict[str, object]:
    """Keep the same reviewed quantities in individual and workspace run documents."""
    detail = export_run_detail(db, actor, run, catalog_fingerprint=catalog_fingerprint)
    document = detail.model_dump(mode="json", by_alias=True)
    if actor.delegated is None:
        document["quantities"] = [
            item.model_dump(mode="json") for item in read_quantities(db, run.workspace_id, run.id)
        ]
    return document


def _iter_members(
    db: Session,
    actor: Principal,
    run: Run,
    include: frozenset[str],
    *,
    buffer: _ChunkedBuffer,
    sources: SourceSelection,
    audit_included: bool,
    allowed_run_ids: frozenset[UUID] | None = None,
) -> Iterator[bytes]:
    with _BudgetedArchive(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        _write_json(
            archive,
            MANIFEST_MEMBER,
            _manifest(db, run, include, sources=sources, audit_included=audit_included),
        )
        yield from _drain(buffer)

        if "metadata" in include:
            detail = run_document(db, actor, run)
            if actor.delegated is None and (
                notes := list(export_notes(db, run.workspace_id, run.id))
            ):
                detail["notes"] = notes
            _write_json(archive, "run.json", detail)
            yield from _write_json_array(
                archive,
                buffer,
                "curation_actions.json",
                _curation_actions(db, run, allowed_run_ids=allowed_run_ids),
            )
        if "timeseries" in include:
            yield from _write_timeseries(archive, buffer, db, actor, run)
        if "assays" in include:
            yield from _write_csv(
                archive, buffer, "samples.csv", SAMPLES_HEADER, _sample_rows(db, run)
            )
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
    if actor.delegated is not None:
        return False
    workspace = actor.active_workspace
    return workspace is not None and role_at_least(workspace.role, "admin")


def _drain(buffer: _ChunkedBuffer) -> Iterator[bytes]:
    if buffer.pending >= CHUNK_SIZE:
        yield buffer.take()


def _write_json(archive: zipfile.ZipFile, member: str, payload: Any) -> None:
    archive.writestr(member, json.dumps(payload, indent=2, default=str))


def _open_text(archive: zipfile.ZipFile, member: str) -> io.TextIOWrapper:
    # Unseekable sink requires force_zip64=True; otherwise members over 2 GiB fail mid-stream.
    return io.TextIOWrapper(
        archive.open(member, "w", force_zip64=True),
        encoding="utf-8",
        newline="",
    )


def _write_csv(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    member: str,
    header: Sequence[str],
    rows: Iterable[Sequence[Any]],
) -> Iterator[bytes]:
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
    with _open_text(archive, member) as stream:
        for payload in payloads:
            stream.write(f"{json.dumps(payload, default=str)}\n")
            yield from _drain(buffer)
    yield from _drain(buffer)


def _write_source(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    source: Source,
) -> Iterator[bytes]:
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
    sources: SourceSelection,
    audit_included: bool,
) -> dict[str, Any]:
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
                        **source.read_under,
                        "checksum_sha256": source.checksum,
                        "integrity": "verified_sha256"
                        if source.checksum is not None
                        else "unverified_source",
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
            "ineligible_values": "reported_with_reason_when_available",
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
        **({"import_omissions": sources.reports} if sources.reports else {}),
        **({"clock_reviews": sources.clocks} if sources.clocks else {}),
    }
    if "assays" in include:
        manifest["assay_projection_count"] = (
            db.query(AssayResult)
            .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
            .filter(AssayResult.run_id == run.id, _assay_projection())
            .count()
        )
    if "timeseries" in include:
        manifest["metric_versions"] = metric_versions(db, run)
    return manifest


def _write_timeseries(
    archive: zipfile.ZipFile,
    buffer: _ChunkedBuffer,
    db: Session,
    actor: Principal,
    run: Run,
    *,
    member_prefix: str = "",
) -> Iterator[bytes]:
    series_rows: list[tuple[Any, ...]] = []
    # Write timeseries.csv before series.csv so channels stream without
    # a second DB pass; every ZIP reader resolves members by name from the central directory.
    with _open_text(archive, f"{member_prefix}timeseries.csv") as stream:
        SafeCsvWriter(stream).writerow(TIMESERIES_HEADER)
        for batch in iter_timeseries_batches(db, actor, run, series_rows):
            stream.write(batch)
            yield from _drain(buffer)
    yield from _drain(buffer)
    yield from _write_csv(archive, buffer, f"{member_prefix}series.csv", SERIES_HEADER, series_rows)


type _KeysetColumn = ColumnElement[object] | InstrumentedAttribute[object]


@overload
def _keyset_rows[Columns: tuple[object, ...]](
    query: RowReturningQuery[Columns],
    *keys: _KeysetColumn,
) -> Iterator[Columns]: ...


@overload
def _keyset_rows[Model: Sample | RunEvent | ProcessPhase | CurationAction | AuditLog](
    query: Query[Model],
    *keys: _KeysetColumn,
) -> Iterator[Model]: ...


def _keyset_rows(
    query: Query[Sample | RunEvent | ProcessPhase | CurationAction | AuditLog]
    | RowReturningQuery[tuple[object, ...]],
    *keys: _KeysetColumn,
) -> Iterator[Sample | RunEvent | ProcessPhase | CurationAction | AuditLog | tuple[object, ...]]:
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


def _sample_rows(
    db: Session,
    run: Run,
    counter: list[int] | None = None,
) -> Iterator[tuple[Any, ...]]:
    """Export every physical sample on ``run``, including samples without assay results."""
    query = (
        db.query(Sample).options(undefer(Sample.correction_history)).filter(Sample.run_id == run.id)
    )
    for sample in _keyset_rows(
        query,
        func.coalesce(Sample.sample_time_hours, float("-inf")),
        Sample.sample_code,
        Sample.id,
    ):
        if counter is not None:
            counter[0] += 1
        yield (
            sample.id,
            sample.sample_code,
            sample.sample_name,
            sample.sample_time_hours,
            sample.sample_ts_utc,
            sample.sample_ts_raw,
            sample.timezone,
            sample.time_source,
            sample.source_type,
            sample.data_source_id,
            sample.ingestion_job_id,
            sample.run_event_id,
            sample.phase_label,
            sample.volume_ml,
            sample.withdrawal_kind,
            json.dumps(sample.kind_origin, sort_keys=True)
            if sample.kind_origin is not None
            else None,
            json.dumps(sample.storage_condition, sort_keys=True)
            if sample.storage_condition is not None
            else None,
            json.dumps(sample.correction_history, sort_keys=True)
            if sample.correction_history is not None
            else "[]",
            sample.created_at,
        )


def _assay_projection() -> ColumnElement[bool]:
    return and_(
        Acquisition.source_kind == "timeseries",
        AssayResult.observation_origin["kind"].astext == "source_cell",
    )


def _assay_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    for _, _, row in assay_export_rows(db, run):
        yield row


def assay_export_rows(db: Session, run: Run) -> Iterator[tuple[UUID, int | None, tuple[Any, ...]]]:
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
        row = (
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
            sample.volume_ml,
            sample.withdrawal_kind,
            json.dumps(sample.kind_origin, sort_keys=True),
            canonical_bytes(result.value_json, ASCII_SPACED).decode()
            if result.value_json is not None
            else None,
        )
        yield sample.id, result.repeat_ordinal, row


def _event_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
    query = db.query(RunEvent).filter(RunEvent.run_id == run.id)
    for event in _keyset_rows(
        query,
        func.coalesce(RunEvent.event_ts_utc, cast("-infinity", RunEvent.event_ts_utc.type)),
        *event_order(),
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
            event.event_kind,
            json.dumps(event.kind_origin, sort_keys=True),
            json.dumps(event.trigger, sort_keys=True),
        )


def _phase_rows(db: Session, run: Run) -> Iterator[tuple[Any, ...]]:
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


def _curation_actions(
    db: Session,
    run: Run,
    *,
    allowed_run_ids: frozenset[UUID] | None = None,
) -> Iterator[dict[str, Any]]:
    query = db.query(CurationAction).filter(
        CurationAction.workspace_id == run.workspace_id,
        CurationAction.audit_target_metadata.contains({"run_ids": [str(run.id)]}),
    )
    removed = {
        str(key)
        for key in db.scalars(
            select(DataSource.id).where(
                DataSource.run_id == run.id, DataSource.removed_at.is_not(None)
            )
        )
    }
    for action in _keyset_rows(query, CurationAction.created_at, CurationAction.id):
        if not curation_action_in_scope(action, allowed_run_ids):
            continue
        targets = action.target_identity
        if isinstance(targets, dict):
            targets = [targets]
        if (
            removed
            and bool(targets)
            and all(
                str(item.get("primary", item).get("data_source_id")) in removed for item in targets
            )
        ):
            continue
        yield {field: getattr(action, field) for field in CURATION_ACTION_FIELDS}


def _audit_rows(db: Session, run: Run) -> Iterator[dict[str, Any]]:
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
