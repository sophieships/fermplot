"""Reading a staged file without writing: a draft profile for it, and a full read under one."""

from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile.admission import DELIMITED_EXTENSIONS, admit_name
from app.core.layout_profile.executor import list_series
from app.core.layout_profile.grammar import DelimitedContainer, LayoutProfile, profile_digest
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.refusal import (
    LAYOUT_BOUND_EXCEEDED,
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_PROFILE_INVALID,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.sniff import Sheet, read_sheet
from app.core.profiled_table import (
    PARSER_VERSION,
    TIMESTAMP_POLICY,
    ProfiledTableProducer,
    profiled_interpretation,
)
from app.core.record_producers import ParseResult, RawRecord
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import MeasurementType, StagedSourceFile, Unit
from app.schemas.source_files import (
    AccountingRead,
    ChannelBindingRead,
    ChannelCandidatesRead,
    MetricCandidateRead,
    MetricRef,
    ProposalRead,
    ReadingRead,
    SampleRowRead,
    SeriesCountRead,
    SeriesRead,
    SourceFileInspection,
    SourceFilePreview,
    SourceFileRefusalRead,
    SourceFileSeriesRead,
    UnitRef,
)
from app.services.column_resolution import ColumnResolution, resolve_column
from app.services.empty_ingestion import (
    EMPTY_PARSE_CODE,
    empty_ingestion_code,
    unnormalized_failure,
    unparsed_failure,
)
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_resolver import MetricResolver
from app.services.scientific_catalog import (
    metric_row_fingerprints,
    unit_evidence_fingerprints,
    unit_tree_fingerprints,
)
from app.services.scientific_eligibility import UnitFingerprints, channel_ineligibility_reason
from app.services.unit_resolution import UnitResolver, load_unit_resolver

SAMPLE_ROWS = 20
CANDIDATES = 5
CANDIDATE_CHANNELS = 256
PREVIEW_KIND = "layout_preview"
PREVIEW_BOUND_EXCEEDED = "preview_bound_exceeded"
MIB = 1024 * 1024
PREVIEW_BYTES = {"delimited": 5 * MIB, "workbook": 3 * MIB}
PREVIEW_RECORDS = 300_000
_RECORDED = frozenset({"step", "code", "message"})


def _metric(metric: MeasurementType) -> MetricRef:
    return MetricRef(id=metric.id, code=metric.code, name=metric.name)


def _unit(unit: Unit | None) -> UnitRef | None:
    return None if unit is None else UnitRef(id=unit.id, symbol=unit.symbol)


def _sample(sheet: Sheet) -> list[SampleRowRead]:
    rows = [(sheet.header_index, list(sheet.header))]
    if sheet.units is not None:
        rows.append((sheet.header_index + 1, list(sheet.units)))
    rows.extend(sheet.rows[:SAMPLE_ROWS])
    return [
        SampleRowRead(row=index + 1, cells=[echo(cell) for cell in cells]) for index, cells in rows
    ]


def _channels(sheet: Sheet, proposal: Proposal) -> list[tuple[str, int]]:
    """Name each channel the draft reads or offers to read, with the column it is named in."""
    roles: dict[int, set[str]] = defaultdict(set)
    offered = [proposal.fields, *(o.sets for q in proposal.questions for o in q.options)]
    for sets in offered:
        for path, role in sets.items():
            head, _, position = path.partition(".")
            if head == "columns" and isinstance(role, Mapping):
                roles[int(position)].add(role["role"])
    long = proposal.fields.get("shape") == "long"
    channels: dict[str, int] = {}
    for position in sorted(roles):
        if "value" in roles[position] and not long:
            channels.setdefault(sheet.header[position], position)
        if "tag" in roles[position]:
            for _, text in sheet.cells(position):
                if text.strip():
                    channels.setdefault(text.strip(), position)
    return list(channels.items())[:CANDIDATE_CHANNELS]


def _candidates(db: Session, channels: list[tuple[str, int]]) -> list[ChannelCandidatesRead]:
    resolver = MetricResolver(db)
    units = {unit.id: unit for unit in db.scalars(select(Unit))}
    return [
        ChannelCandidatesRead(
            channel=echo(name),
            column_position=position,
            candidates=[
                MetricCandidateRead(
                    metric=_metric(metric),
                    score=score,
                    canonical_unit=_unit(units.get(metric.default_unit_id)),
                )
                for metric, score in resolver.ranked(name, CANDIDATES)
            ],
        )
        for name, position in channels
    ]


def _refusal(code: str, message: str, context: Mapping[str, Any]) -> SourceFileRefusalRead:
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


def inspect_staged_file(db: Session, row: StagedSourceFile, path: Path) -> SourceFileInspection:
    """Return a staged file's table, its draft profile and the metrics each channel resembles.

    Nothing is applied: each channel's candidates are suggestions. A name no delimited
    profile reads, or bytes the proposer finds no table in, come back with the refusal
    in place of the draft.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the delimited byte bound.
    """
    try:
        if not row.original_name.lower().endswith(DELIMITED_EXTENSIONS):
            raise LayoutRefusal(
                LAYOUT_CONTAINER_MISMATCH,
                f"Only {', '.join(DELIMITED_EXTENSIONS)} files are inspected",
                {"container": "delimited", "extensions": list(DELIMITED_EXTENSIONS)},
            )
        _admit(row.size_bytes, PREVIEW_BYTES["delimited"])
        sheet = read_sheet(path.read_bytes())
        proposal = propose_sheet(sheet)
    except LayoutRefusal as exc:
        return SourceFileInspection(
            id=row.id,
            sha256=row.sha256,
            container=None,
            sample=[],
            proposal=None,
            channels=[],
            refusal=_refusal(exc.code, str(exc), exc.context),
        )
    return SourceFileInspection(
        id=row.id,
        sha256=row.sha256,
        container=DelimitedContainer(
            kind="delimited", encoding=sheet.encoding, delimiter=sheet.delimiter
        ),
        sample=_sample(sheet),
        proposal=ProposalRead.model_validate(proposal, from_attributes=True),
        channels=_candidates(db, _channels(sheet, proposal)),
        refusal=None,
    )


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
    if resolved is None:
        return None
    return ChannelBindingRead(
        metric=None if resolved.metric is None else _metric(resolved.metric),
        method=resolved.method,
        confidence=resolved.confidence,
        candidates=resolved.candidates,
        unit_resolution=resolved.unit_state.value,
        unit=_unit(units.get(resolved.unit_id)),
    )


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
) -> str:
    """Return the digest of what a preview shows.

    It covers the file, the profile, the reader, the zone, each channel's binding and
    whether its readings would be withheld, and for every metric and unit a channel binds
    to its row as stored and its catalogue fingerprints, and nothing else.
    """
    rows = metric_row_fingerprints(db)
    metrics = unit_evidence_fingerprints(db)
    trees = unit_tree_fingerprints(db)
    channels = {
        name: None if bound is None else {
            "metric": None if bound.metric is None else str(bound.metric.id),
            "unit": None if bound.unit_id is None else str(bound.unit_id),
            "unit_resolution": bound.unit_state.value,
            "method": bound.method,
            "withheld": withheld[name],
        }
        for name, bound in bindings.items()
    }
    pinned = [binding for binding in channels.values() if binding is not None]
    return canonical_digest({
        "profile": ARTIFACT_V1.name,
        "kind": PREVIEW_KIND,
        "file_sha256": sha256,
        "profile_digest": profile_digest(profile),
        "grammar_version": profile.grammar_version,
        "parser_version": PARSER_VERSION,
        "timestamp_policy": TIMESTAMP_POLICY,
        "timezone": timezone,
        "channels": channels,
        "metrics": {
            b["metric"]: {"row": rows[b["metric"]], "unit_evidence": metrics[b["metric"]]}
            for b in pinned
            if b["metric"]
        },
        "units": {b["unit"]: trees[b["unit"]] for b in pinned if b["unit"]},
    }, ARTIFACT_V1)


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
    return _refusal(code, safe_failure_message(code, context), context)


def _read_preview(
    db: Session,
    row: StagedSourceFile,
    profile: LayoutProfile,
    timezone: str | None,
    producer: ProfiledTableProducer,
    result: ParseResult,
) -> SourceFilePreview:
    if not result["success"]:
        code, context = result["error_code"], result.get("error_context") or {}
        return SourceFilePreview(
            id=row.id,
            sha256=row.sha256,
            profile_digest=profile_digest(profile),
            preview_digest=_preview_digest(db, row.sha256, profile, timezone, {}, {}),
            series=[],
            accounting=None,
            refusal=_refusal(code, safe_failure_message(code, context), context),
        )
    gathered: dict[str, _Channel] = {}
    for record in result["raw_records"]:
        channel = gathered.get(record["column_name"])
        if channel is None:
            channel = gathered[record["column_name"]] = _Channel(record)
        channel.add(record)
    metrics, units = MetricResolver(db), load_unit_resolver(db)
    bindings = {
        name: resolve_column(db, producer, metrics, units, name, gathered[name].unit_raw)
        for name in sorted(gathered)
    }
    fingerprints = unit_evidence_fingerprints(db)
    withheld = {name: _withheld(bound, units, fingerprints) for name, bound in bindings.items()}
    catalogue = {unit.id: unit for unit in db.scalars(select(Unit))}
    metadata = result["metadata"]
    refusal = _empty_refusal(db, producer, metadata, gathered, bindings)
    return SourceFilePreview(
        id=row.id,
        sha256=row.sha256,
        profile_digest=profile_digest(profile),
        preview_digest=_preview_digest(db, row.sha256, profile, timezone, bindings, withheld),
        series=[] if refusal is not None else [
            SeriesRead(
                channel=name,
                column_position=gathered[name].position,
                unit_symbol=gathered[name].unit_raw,
                record_count=gathered[name].count,
                first=_reading(gathered[name].first),
                last=_reading(gathered[name].last),
                binding=_binding(binding, catalogue),
                withheld=withheld[name],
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
    """Refuse a profile the preview does not read the staged file under.

    Raises:
        LayoutRefusal: ``layout_profile_invalid`` for a profile whose target is not
            ``timeseries``, or the admission refusal of a container the file's name does not
            fit.
    """
    if profile.target != "timeseries":
        raise LayoutRefusal(
            LAYOUT_PROFILE_INVALID,
            f"A {profile.target} layout_profile is not previewed",
            {"target": profile.target},
        )
    admit_name(row.original_name, profile)


def preview_staged_file(
    db: Session, row: StagedSourceFile, path: Path, profile: LayoutProfile, timezone: str | None
) -> SourceFilePreview:
    """Read a staged file in full under a profile, and bind its channels as normalisation would.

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
    _admit(row.size_bytes, PREVIEW_BYTES[profile.container.kind])
    interpretation = profiled_interpretation(profile, timezone)
    result = ProfiledTableProducer(
        None, interpretation, max_records=PREVIEW_RECORDS
    ).parse_to_raw(str(path))
    context = result.get("error_context") or {}
    if result.get("error_code") == LAYOUT_BOUND_EXCEEDED and context.get("bound") == "records":
        raise _past_bound("records", context["limit"], context["found"])
    with scientific_read_session(db.get_bind()) as snapshot:
        producer = ProfiledTableProducer(snapshot, interpretation)
        return _read_preview(snapshot, row, profile, timezone, producer, result)


def staged_series(size: int, source: BinaryIO, profile: LayoutProfile) -> list[tuple[str, int]]:
    """Return the series a staged file holds under a profile that selects none, in file order.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the preview's byte bound
            for its container.
        LayoutRefusal: When the file, or a row's identifier or series key, is refused, with
            the code and cell ingestion would record.
    """
    _admit(size, PREVIEW_BYTES[profile.container.kind])
    return list_series(source.read(), profile)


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
        refusal = _refusal(exc.code, safe_failure_message(exc.code, exc.context), exc.context)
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
