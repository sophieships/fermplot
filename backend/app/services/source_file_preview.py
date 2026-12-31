"""Preview a staged source file under a layout profile without writing."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from itertools import groupby, islice
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile import (
    LAYOUT_BOUND_EXCEEDED,
    LAYOUT_UNIT_CONFLICT,
    LayoutProfile,
    LayoutRefusal,
    admit_name,
    echo,
    fingerprint_layout,
    list_series,
    preview_samples,
    profile_digest,
)
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import (
    ProfiledTableProducer,
    profiled_interpretation,
)
from app.core.record_producers import ParseResult, RawRecord, unit_may_be_cut
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import MeasurementType, StagedSourceFile, Unit
from app.schemas.source_files import (
    AccountingRead,
    ChannelBindingRead,
    MetricRef,
    ReadingRead,
    SeriesRead,
    SourceCellRead,
    SourceFilePreview,
    SourceFileRefusalRead,
    UnitRef,
)
from app.services.channel_rules import (
    RULES_STALE,
    Rules,
    bind_channel,
    rules_document,
    stale_rules,
)
from app.services.column_resolution import ColumnResolution
from app.services.empty_ingestion import (
    EMPTY_PARSE_CODE,
    empty_ingestion_code,
    unnormalized_failure,
    unparsed_failure,
)
from app.services.gas_flow_check import GasProblem
from app.services.import_omissions import omission_page
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_resolver import MetricResolver
from app.services.preview_records import PreviewRecords
from app.services.scientific_catalog import (
    metric_row_fingerprints,
    unit_evidence_fingerprints,
    unit_tree_fingerprints,
)
from app.services.scientific_eligibility import UnitFingerprints, channel_ineligibility_reason
from app.services.species_conversion import load_species_rows
from app.services.unit_resolution import UnitResolver, load_unit_resolver

PREVIEW_KIND = "layout_preview"
PREVIEW_BOUND_EXCEEDED = "preview_bound_exceeded"
MIB = 1024 * 1024
PREVIEW_BYTES = {"delimited": 5 * MIB, "workbook": 3 * MIB}
PREVIEW_RECORDS = 300_000
_RECORDED = frozenset({"step", "code", "message"})


def metric_ref(metric: MeasurementType) -> MetricRef:
    return MetricRef(id=metric.id, code=metric.code, name=metric.name)


def unit_ref(unit: Unit | None) -> UnitRef | None:
    return None if unit is None else UnitRef(id=unit.id, symbol=unit.symbol)


def refusal_read(code: str, message: str, context: Mapping[str, Any]) -> SourceFileRefusalRead:
    return SourceFileRefusalRead(code=code, message=message, context=dict(context))


def _past_bound(bound: str, limit: int, found: int) -> Refusal:
    return Refusal(
        RefusalKind.TOO_LARGE,
        PREVIEW_BOUND_EXCEEDED,
        message=f"The file exceeds the preview's {bound} bound: {found} is over {limit}",
        bound=bound,
        limit=limit,
        found=found,
    )


def _admit(size: int, limit: int) -> None:
    if size > limit:
        raise _past_bound("bytes", limit, size)


def admit_size(row: StagedSourceFile, container: str) -> None:
    """Refuse a staged file over the preview's byte bound for its container.

    Raises:
        Refusal: ``preview_bound_exceeded`` naming the ``bytes`` bound.
    """
    _admit(row.size_bytes, PREVIEW_BYTES[container])


def _selected_sample(records: list[RawRecord], left: int) -> list[SourceCellRead]:
    sample = []
    for index, readings in islice(groupby(records, key=lambda r: r["row_index"]), 3):
        cells: dict[int, str] = {}
        for record in islice(readings, 8):
            cells[record["time_column_position"]] = record["time_raw"]
            cells[record["column_position"]] = record["value_raw"]
        sample.extend(
            SourceCellRead(row=index + 1, column=left + position, text=echo(text))
            for position, text in sorted(cells.items())
        )
    return sample


def _reading(record: RawRecord) -> ReadingRead:
    return ReadingRead(
        row=record["row_index"] + 1,
        time_hours=record["time_hours"],
        ts_utc=record["ts_utc"],
        value=record["value_numeric"],
        value_raw=record["value_raw"],
    )


class _Channel:
    def __init__(self, record: RawRecord) -> None:
        self.position = record["column_position"]
        self.unit_raw = record["unit_raw"]
        self.count = 0
        self.first = self.last = record

    def add(self, record: RawRecord) -> None:
        self.unit_raw = record["unit_raw"]
        if record["time_hours"] < self.first["time_hours"]:
            self.first = record
        if record["time_hours"] >= self.last["time_hours"]:
            self.last = record


def _binding(
    resolved: ColumnResolution | None, units: Mapping[Any, Unit]
) -> ChannelBindingRead | None:
    if resolved is None or resolved.ignore_reason is not None:
        return None
    return ChannelBindingRead(
        metric=None if resolved.metric is None else metric_ref(resolved.metric),
        method=resolved.method,
        confidence=resolved.confidence,
        candidates=resolved.candidates,
        unit_resolution=resolved.unit_state.value,
        unit=unit_ref(units.get(resolved.unit_id)),
    )


def _stated(unit_raw: str | None) -> str | None:
    return None if unit_may_be_cut(unit_raw) else unit_raw


def _withheld(
    bound: ColumnResolution | None, units: UnitResolver, fingerprints: UnitFingerprints
) -> str | None:
    if bound is None or bound.metric is None:
        return None
    return channel_ineligibility_reason(bound.metric, bound, units, unit_fingerprints=fingerprints)


def _preview_digest(
    db: Session,
    sha256: str,
    profile: LayoutProfile,
    timezone: str | None,
    bindings: Mapping[str, ColumnResolution | None],
    withheld: Mapping[str, str | None],
    rules: Rules,
) -> str:
    rows = metric_row_fingerprints(db)
    metrics = unit_evidence_fingerprints(db)
    trees = unit_tree_fingerprints(db)
    species = load_species_rows(
        db,
        {
            code
            for bound in bindings.values()
            if bound is not None and bound.metric is not None
            for code in (bound.metric.species, bound.metric.reported_as)
            if code is not None
        },
    )
    channels = {
        name: None
        if bound is None
        else {
            "metric": None if bound.metric is None else str(bound.metric.id),
            "unit": None if bound.unit_id is None else str(bound.unit_id),
            "unit_resolution": bound.unit_state.value,
            "method": bound.method,
            "withheld": withheld[name],
            "ignore_reason": bound.ignore_reason,
        }
        for name, bound in bindings.items()
    }
    pinned = [binding for binding in channels.values() if binding is not None]
    interpretation = (
        samples_interpretation if profile.target == "samples" else profiled_interpretation
    )(profile, timezone)
    document = {
        "profile": ARTIFACT_V1.name,
        "kind": PREVIEW_KIND,
        "file_sha256": sha256,
        "profile_digest": profile_digest(profile),
        "rules": rules_document(rules),
        "grammar_version": profile.grammar_version,
        "parser_version": interpretation.parser_version,
        "timestamp_policy": interpretation.timestamp_policy,
        "timezone": timezone,
        "channels": channels,
        "metrics": {
            b["metric"]: {"row": rows[b["metric"]], "unit_evidence": metrics[b["metric"]]}
            for b in pinned
            if b["metric"] is not None
        },
        "units": {b["unit"]: trees[b["unit"]] for b in pinned if b["unit"] is not None},
    }
    if species:
        document["species"] = {
            code: {column.name: getattr(row, column.name) for column in row.__table__.columns}
            for code, row in species.items()
        }
    return canonical_digest(document, ARTIFACT_V1)


def _empty_refusal(
    db: Session,
    producer: ProfiledTableProducer,
    metadata: Mapping[str, Any],
    gathered: Mapping[str, _Channel],
    bindings: Mapping[str, ColumnResolution | None],
) -> SourceFileRefusalRead | None:
    """Return the empty-ingestion refusal if no rows parse or bind to a metric, else None."""
    rows_parsed = sum(channel.count for channel in gathered.values())
    rows_normalized = sum(
        gathered[name].count
        for name, bound in bindings.items()
        if bound is not None and bound.metric is not None
    )
    code = empty_ingestion_code(rows_parsed, rows_normalized)
    if code is None:
        return None
    if code == EMPTY_PARSE_CODE:
        _, detail = unparsed_failure(
            int(metadata.get("total_rows") or 0),
            rows_parsed,
            metadata.get("original_columns") or [],
        )
    else:
        _, detail = unnormalized_failure(
            rows_parsed,
            db.query(MeasurementType).count(),
            [
                name
                for name, bound in bindings.items()
                if bound is not None and bound.metric is None
            ],
            {name: producer.column_label(name) for name in gathered},
            source_format=producer.source_format,
            column_noun=producer.column_noun,
        )
    context = {key: value for key, value in detail.items() if key not in _RECORDED}
    return refusal_read(code, safe_failure_message(code, context), context)


def _bind(
    db: Session,
    rules: Rules,
    producer: ProfiledTableProducer,
    units: UnitResolver,
    gathered: Mapping[str, _Channel],
) -> tuple[dict[str, ColumnResolution | None], dict[str, LayoutRefusal]]:
    """Bind channels sorted by name and collect per-channel layout refusals.

    On a unit conflict (except non-molar gas flow), rebinds with ``unit_raw=None`` so
    the preview still displays the rule's declared binding alongside the refusal.
    """
    metrics = MetricResolver(db)
    bindings: dict[str, ColumnResolution | None] = {}
    conflicts: dict[str, LayoutRefusal] = {}
    for name in sorted(gathered):
        try:
            bindings[name] = bind_channel(
                db,
                rules,
                producer,
                metrics,
                units,
                name,
                producer.binding_unit(name, gathered[name].unit_raw),
                source_header=producer.channel_header(name),
            )
        except LayoutRefusal as exc:
            conflicts[name] = exc
            bindings[name] = (
                bind_channel(db, rules, producer, metrics, units, name, None)
                if exc.code == LAYOUT_UNIT_CONFLICT
                and exc.context.get("reason") != GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW
                else None
            )
    return bindings, conflicts


def _read_preview(
    db: Session,
    row: StagedSourceFile,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
    producer: ProfiledTableProducer,
    result: ParseResult,
    omission_offset: int,
) -> SourceFilePreview:
    def refused(code: str, context: Mapping[str, Any]) -> SourceFilePreview:
        return SourceFilePreview(
            id=row.id,
            sha256=row.sha256,
            profile_digest=profile_digest(profile),
            preview_digest=_preview_digest(db, row.sha256, profile, timezone, {}, {}, rules),
            series=[],
            accounting=None,
            refusal=refusal_read(code, safe_failure_message(code, context), context),
        )

    stale = stale_rules(db, rules)
    if not result["success"] or stale:
        code = RULES_STALE if stale else result["error_code"]
        return refused(code, {"rules": stale} if stale else result.get("error_context") or {})
    gathered: dict[str, _Channel] = {}
    for record in result["raw_records"]:
        channel = gathered.get(record["column_name"])
        if channel is None:
            channel = gathered[record["column_name"]] = _Channel(record)
        channel.add(record)
    for name, channel in gathered.items():
        channel.count = result["metadata"]["accounting"]["records_per_channel"][name]
    units = load_unit_resolver(db)
    bindings, conflicts = _bind(db, rules, producer, units, gathered)
    fingerprints = unit_evidence_fingerprints(db)
    withheld = {
        name: conflicts[name].code if name in conflicts else _withheld(bound, units, fingerprints)
        for name, bound in bindings.items()
    }
    catalogue = {unit.id: unit for unit in db.scalars(select(Unit))}
    metadata = result["metadata"]
    conflict = next(iter(conflicts.values()), None)
    refusal = (
        _empty_refusal(db, producer, metadata, gathered, bindings)
        if conflict is None
        else refusal_read(
            conflict.code,
            safe_failure_message(conflict.code, conflict.context),
            conflict.context,
        )
    )
    return SourceFilePreview(
        id=row.id,
        sha256=row.sha256,
        profile_digest=profile_digest(profile),
        preview_digest=_preview_digest(
            db, row.sha256, profile, timezone, bindings, withheld, rules
        ),
        layout_fingerprint=fingerprint_layout(metadata["layout_signature"]),
        series=[
            SeriesRead(
                channel=name,
                column_position=gathered[name].position,
                unit_symbol=_stated(producer.binding_unit(name, gathered[name].unit_raw)),
                record_count=gathered[name].count,
                first=_reading(gathered[name].first),
                last=_reading(gathered[name].last),
                binding=_binding(binding, catalogue),
                withheld=withheld[name],
                ignore_reason=None if binding is None else binding.ignore_reason,
            )
            for name, binding in bindings.items()
        ],
        accounting=AccountingRead(
            total_rows=metadata["total_rows"],
            omissions=omission_page(metadata["accounting"].get("omissions", []), omission_offset),
            missing_channels=sorted(
                set(metadata["accounting"].get("omitted_channels", ())) - gathered.keys()
            ),
            first_column=metadata["first_column"],
            preamble_sample=metadata["preamble_sample"],
            selected_sample=_selected_sample(result["raw_records"], metadata["first_column"]),
            **{
                key: value
                for key, value in metadata["accounting"].items()
                if key not in {"records_per_channel", "omissions", "omitted_channels"}
            },
        ),
        refusal=refusal,
    )


def admit_preview(row: StagedSourceFile, profile: LayoutProfile) -> None:
    admit_name(row.original_name, profile)


@dataclass(frozen=True)
class Previewed:
    """Staged file preview paired with its table layout signature (None if unreadable)."""

    preview: SourceFilePreview
    layout_signature: dict[str, Any] | None


def preview_staged_file(
    db: Session,
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
    *,
    omission_offset: int = 0,
) -> SourceFilePreview:
    return read_staged_file(
        db, row, path, profile, timezone, rules, omission_offset=omission_offset
    ).preview


def read_staged_file(
    db: Session,
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
    *,
    omission_offset: int = 0,
) -> Previewed:
    """Parse a staged file in full under ``profile`` and bind channels without writing.

    A failed parse or stale rule pin returns a refusal with no series. A successful parse
    lists every channel with readings before conversion and flags any withheld binding.
    Read the catalog once after parsing so the preview and digest describe the same state.

    Raises:
        Refusal: ``preview_bound_exceeded`` if bytes or ``PREVIEW_RECORDS`` are exceeded.
        ScientificReadUnavailable: When the catalog snapshot exhausts its budget.
    """
    result = parse_staged_file(row, path, profile, timezone, omission_offset)
    return describe_profile_read(
        db, row, profile, timezone, rules, result, omission_offset=omission_offset
    )


def parse_staged_file(
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    timezone: str | None,
    omission_offset: int = 0,
) -> ParseResult:
    """Validate every row using the bounded preview buffer before assigning a new run."""
    admit_size(row, profile.container.kind)
    interpretation = profiled_interpretation(profile, timezone)
    result: ParseResult
    batch = PreviewRecords(profile, omission_offset)
    if profile.target == "samples":
        try:
            result = preview_samples(
                path.read_bytes(),
                profile,
                timezone,
                limit=PREVIEW_RECORDS,
                batch=batch,
                uploaded_at=row.created_at,
            )
        except LayoutRefusal as exc:
            result = {
                "success": False,
                "error": str(exc),
                "error_code": exc.code,
                "error_context": exc.context,
                "raw_records": [],
                "metadata": {},
            }
    else:
        result = ProfiledTableProducer(
            interpretation, max_records=PREVIEW_RECORDS, uploaded_at=row.created_at
        ).parse_to_raw(str(path), batch=batch)
    context = result.get("error_context") or {}
    if result.get("error_code") == LAYOUT_BOUND_EXCEEDED and context.get("bound") == "records":
        raise _past_bound("records", context["limit"], context["found"])
    return result


def describe_profile_read(
    db: Session,
    row: StagedSourceFile,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
    result: ParseResult,
    *,
    omission_offset: int = 0,
) -> Previewed:
    """Bind channels for a completed parse result inside a read-only catalog snapshot."""
    with scientific_read_session(db.get_bind()) as snapshot:
        producer = ProfiledTableProducer(profiled_interpretation(profile, timezone))
        preview = _read_preview(
            snapshot, row, profile, timezone, rules, producer, result, omission_offset
        )
    signature = result["metadata"]["layout_signature"] if result["success"] else None
    return Previewed(preview, signature)


def staged_series(
    size: int, source: BinaryIO, profile: LayoutProfile, read: Collection[str] = ()
) -> list[tuple[str, int]]:
    """List ``(series_name, count)`` pairs in file order for an unselected profile.

    Check file structure, row identifiers, and series keys across the file. For workbooks,
    read controls which series-specific time and value cells are checked.

    Raises:
        Refusal: ``preview_bound_exceeded`` when ``size`` exceeds the container byte bound.
        LayoutRefusal: When the file, row identity, series key, or a checked cell is invalid.
    """
    _admit(size, PREVIEW_BYTES[profile.container.kind])
    return list_series(source.read(), profile, read)
