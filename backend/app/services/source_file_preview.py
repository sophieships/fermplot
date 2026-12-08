"""Reading a staged file in full under a layout profile, writing nothing."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile.admission import admit_name
from app.core.layout_profile.grammar import LayoutProfile, profile_digest
from app.core.layout_profile.refusal import (
    LAYOUT_BOUND_EXCEEDED,
    LAYOUT_UNIT_CONFLICT,
    LayoutRefusal,
)
from app.core.layout_profile.samples import preview_samples
from app.core.layout_profile.series_listing import list_series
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
    SeriesCountRead,
    SeriesRead,
    SourceFilePreview,
    SourceFileRefusalRead,
    SourceFileSeriesRead,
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
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_resolver import MetricResolver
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
    """Return a catalogue metric by identity, code and name."""
    return MetricRef(id=metric.id, code=metric.code, name=metric.name)


def unit_ref(unit: Unit | None) -> UnitRef | None:
    """Return a catalogue unit by identity and symbol, or None."""
    return None if unit is None else UnitRef(id=unit.id, symbol=unit.symbol)


def refusal_read(code: str, message: str, context: Mapping[str, Any]) -> SourceFileRefusalRead:
    """Return a refusal as a response carries it."""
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


def _reading(record: RawRecord) -> ReadingRead:
    return ReadingRead(
        row=record["row_index"] + 1,
        time_hours=record["time_hours"],
        ts_utc=record["ts_utc"],
        value=record["value_numeric"],
        value_raw=record["value_raw"],
    )


class _Channel:
    """One channel's count, unit and earliest and latest readings, gathered in one pass."""

    def __init__(self, record: RawRecord) -> None:
        self.position = record["column_position"]
        self.unit_raw = record["unit_raw"]
        self.count = 0
        self.first = self.last = record

    def add(self, record: RawRecord) -> None:
        self.count += 1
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
    """Return the unit a channel states, or None when the reader's cut may have changed it."""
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
    """Return the digest of what a preview shows.

    It covers the file, the profile, the channel rules, the reader, the zone, each
    channel's binding or ignore and whether its readings would be withheld, and for every
    metric and unit a channel binds to its catalogue fingerprints and stored definition,
    including the species and reporting basis of bound metrics.
    """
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
    """Return the refusal ingestion records for a file it reads none, or normalises none, of.

    A channel's records normalise exactly when its binding names a metric, as in the
    normalisation loop.
    """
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
    """Return each channel's binding and any refusal, sorted by name.

    A channel stating a unit its rule contradicts is bound as its rule declares, as a
    channel stating no unit is, so the review shows the rule the refusal names.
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
                gathered[name].unit_raw,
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
        series=[
            SeriesRead(
                channel=name,
                column_position=gathered[name].position,
                unit_symbol=_stated(gathered[name].unit_raw),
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
            **{
                key: value
                for key, value in metadata["accounting"].items()
                if key != "records_per_channel"
            },
        ),
        refusal=refusal,
    )


def admit_preview(row: StagedSourceFile, profile: LayoutProfile) -> None:
    """Check that the staged file name fits the profile's container."""
    admit_name(row.original_name, profile)


@dataclass(frozen=True)
class Previewed:
    """A staged file's preview, and the layout signature of the table the profile found.

    Attributes:
        preview: The preview :func:`preview_staged_file` returns.
        layout_signature: The signature of the table read, absent when the profile could
            not read the file.
    """

    preview: SourceFilePreview
    layout_signature: dict[str, Any] | None


def preview_staged_file(
    db: Session,
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
) -> SourceFilePreview:
    """Return the preview of a staged file that :func:`read_staged_file` reads."""
    return read_staged_file(db, row, path, profile, timezone, rules).preview


def read_staged_file(
    db: Session,
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    timezone: str | None,
    rules: Rules,
) -> Previewed:
    """Read a staged file in full under a profile, and bind its channels as normalisation would.

    A channel with a rule binds by it; the others go to the resolver. Rules with a stale
    pin, or a read that fails, bind nothing: the preview carries the refusal ingestion
    would record and no series. A refusal of a read that succeeds still lists every
    channel. A unit contradiction shows the rule's binding and withholds the readings.
    A rule choosing a measured flow metric for a setpoint or a unit outside the molar-flow
    catalog for a gas flow leaves the channel unbound.

    The producer that ingestion runs reads every row, so a refusal anywhere in the file
    comes back with the code, message and cell the ingestion job would record. Readings
    are shown as the file states them, before any unit conversion; nothing is written.
    Every catalogue read behind the response and its digest runs in one read-only snapshot,
    opened once the file is read, so the digest hashes the catalogue the response shows.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the preview's byte bound
            for its container, or yields more than ``PREVIEW_RECORDS`` records.
        ScientificReadUnavailable: When the catalogue snapshot exhausts its budget.
    """
    admit_size(row, profile.container.kind)
    interpretation = profiled_interpretation(profile, timezone)
    result: ParseResult
    if profile.target == "samples":
        try:
            result = preview_samples(path.read_bytes(), profile, timezone, limit=PREVIEW_RECORDS)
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
        result = ProfiledTableProducer(interpretation, max_records=PREVIEW_RECORDS).parse_to_raw(
            str(path)
        )
    context = result.get("error_context") or {}
    if result.get("error_code") == LAYOUT_BOUND_EXCEEDED and context.get("bound") == "records":
        raise _past_bound("records", context["limit"], context["found"])
    with scientific_read_session(db.get_bind()) as snapshot:
        producer = ProfiledTableProducer(interpretation)
        preview = _read_preview(snapshot, row, profile, timezone, rules, producer, result)
    signature = result["metadata"]["layout_signature"] if result["success"] else None
    return Previewed(preview, signature)


def staged_series(
    size: int, source: BinaryIO, profile: LayoutProfile, read: Collection[str] = ()
) -> list[tuple[str, int]]:
    """Return the series a staged file holds under a profile that selects none, in file order.

    A workbook's cells are checked only where a reading of a series in ``read`` reads them,
    as :func:`list_series` checks them.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the preview's byte bound
            for its container.
        LayoutRefusal: When the file, a row's identifier or series key, or a checked cell, is
            refused, with the code and cell ingestion would record.
    """
    _admit(size, PREVIEW_BYTES[profile.container.kind])
    return list_series(source.read(), profile, read)


def series_listing(
    row: StagedSourceFile, path: Path, profile: LayoutProfile
) -> SourceFileSeriesRead:
    """Return a staged file's series in file order, or the refusal ingestion would record.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the preview's byte bound
            for its container.
    """
    try:
        with path.open("rb") as source:
            found = staged_series(row.size_bytes, source, profile)
    except LayoutRefusal as exc:
        listed: list[SeriesCountRead] = []
        refusal = refusal_read(exc.code, safe_failure_message(exc.code, exc.context), exc.context)
    else:
        listed = [SeriesCountRead(label=label, row_count=count) for label, count in found]
        refusal = None
    return SourceFileSeriesRead(
        id=row.id,
        sha256=row.sha256,
        profile_digest=profile_digest(profile),
        series=listed,
        refusal=refusal,
    )
