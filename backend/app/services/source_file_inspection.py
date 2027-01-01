"""Inspecting a staged file without writing: its table, a draft profile and metric suggestions."""

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import IO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.csv_processor import TIME_HOURS_HEADER, TIMESTAMP_HEADER, CSVProcessor
from app.core.layout_profile import (
    DELIMITED_EXTENSIONS,
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_SHEET_NOT_FOUND,
    WORKBOOK_EXTENSIONS,
    LayoutProfile,
    LayoutRefusal,
    Proposal,
    Sheet,
    SheetSurvey,
    Survey,
    WorkbookContainer,
    column_letters,
    echo,
    list_series,
    profile_digest,
    propose_sheet,
    propose_workbook,
    read_sheet,
    survey_workbook,
)
from app.core.record_producers import REACTOR_TERMS
from app.core.source_interpretation import current_interpretation
from app.models.domain import StagedSourceFile, Unit
from app.schemas.source_files import (
    ChannelCandidatesRead,
    InboxOrigin,
    InboxReading,
    MetricCandidateRead,
    ProposalRead,
    SampleRowRead,
    SeriesCountRead,
    SheetRead,
    SourceFileInspection,
    SourceFileSeriesRead,
    TableRead,
)
from app.services.assay_csv import AssayCSVError, parse_assay_csv
from app.services.assay_csv_header import header_has_assay_columns
from app.services.file_kind_inference import FILE_KIND_SAMPLE_BYTES, infer_upload
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.metric_resolver import MetricResolver
from app.services.profile_matching import FileMatches, match_staged_file, surveyed_tables
from app.services.source_file_preview import (
    admit_size,
    metric_ref,
    refusal_read,
    unit_ref,
)
from app.services.source_profile_names import available_name

SAMPLE_ROWS = 20
CANDIDATES = 5
CANDIDATE_CHANNELS = 256
CHOICE_REFUSALS = frozenset({LAYOUT_SHEET_NOT_FOUND, LAYOUT_HEADER_ROW_OUT_OF_RANGE})
_INSPECTED = (*DELIMITED_EXTENSIONS, *WORKBOOK_EXTENSIONS)


_REACTOR = re.compile(rf"(?:{'|'.join(REACTOR_TERMS)})(?:[ _-]?(?:id|name|no\.?))?", re.IGNORECASE)


def _vessels(sheet: Sheet) -> list[str]:
    return list(
        dict.fromkeys(
            value
            for position, header in enumerate(sheet.header)
            if _REACTOR.fullmatch(header) and len(header) > 1
            for _, cells in sheet.all_rows()
            if (value := cells[position].strip())
        )
    )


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
    if proposal.fields.get("header.unnamed"):
        return [(name, p) for p, name in enumerate(sheet.header[:CANDIDATE_CHANNELS])]
    roles: dict[int, set[str]] = defaultdict(set)
    offered = [proposal.fields, *(o.sets for q in proposal.questions for o in q.options)]
    for sets in offered:
        for path, role in sets.items():
            head, _, position = path.partition(".")
            if head == "columns" and isinstance(role, Mapping) and "role" in role:
                roles[int(position)].add(role["role"])
    long = proposal.fields.get("shape") == "long"
    channels: dict[str, int] = {}
    for position in sorted(roles):
        if "value" in roles[position] and not long:
            channels.setdefault(sheet.header[position], position)
        if "tag" in roles[position]:
            for _, cells in sheet.all_rows():
                if len(channels) >= CANDIDATE_CHANNELS:
                    break
                text = cells[position]
                if text.strip():
                    channels.setdefault(text.strip(), position)
    return list(channels.items())[:CANDIDATE_CHANNELS]


def _candidates(
    db: Session, resolver: MetricResolver, channels: list[tuple[str, int]]
) -> list[ChannelCandidatesRead]:
    units = {unit.id: unit for unit in db.scalars(select(Unit))}
    return [
        ChannelCandidatesRead(
            channel=echo(name),
            column_position=position,
            candidates=[
                MetricCandidateRead(
                    metric=metric_ref(metric),
                    score=score,
                    canonical_unit=unit_ref(units.get(metric.default_unit_id)),
                )
                for metric, score in resolver.ranked(name, CANDIDATES)
            ],
        )
        for name, position in channels
    ]


def _sheet_read(sheet: SheetSurvey) -> SheetRead:
    refusal = sheet.refusal
    return SheetRead(
        name=sheet.name,
        kind=sheet.kind,
        hidden=sheet.hidden,
        rows=sheet.rows,
        columns=sheet.columns,
        unlikely=sheet.unlikely,
        tables=[
            TableRead(
                header_row=table.header_row + 1,
                header_rows=table.header_rows,
                units_row=table.units,
                last_row=table.last_row + 1,
                first_column=column_letters(table.left),
                last_column=column_letters(table.right),
                timed=table.timed,
                title=echo(table.title or " · ".join(h for h in table.header if h))
                if not table.timed
                else None,
            )
            for table in sheet.candidates
        ],
        refusal=None
        if refusal is None
        else refusal_read(refusal.code, str(refusal), refusal.context),
    )


class _Inspected:
    """What an inspection found: the sheets a workbook has, and the draft or the refusal."""

    def __init__(self, row: StagedSourceFile) -> None:
        self.row = row
        self.sheets: list[SheetRead] = []
        self.groups: list[list[str]] = []
        self.data: bytes | None = None
        self.survey: Survey | None = None

    def matched(
        self,
        db: Session,
        draft: Sheet | None = None,
        proposal: Proposal | None = None,
        *,
        staging: bool = False,
    ) -> FileMatches:
        if self.data is None:
            return FileMatches(None, [], False)
        kind = "delimited" if self.survey is None else "workbook"
        return match_staged_file(
            db,
            self.row,
            kind,
            self.data,
            survey=self.survey,
            draft=draft,
            proposal=proposal,
            staging=staging,
        )

    def refused(self, db: Session, exc: LayoutRefusal) -> SourceFileInspection:
        found = self.matched(db)
        return SourceFileInspection(
            id=self.row.id,
            sha256=self.row.sha256,
            container=None,
            header_row=None,
            sheets=self.sheets,
            groups=self.groups,
            sample=[],
            proposal=None,
            channels=[],
            refusal=refusal_read(exc.code, str(exc), exc.context),
            layout_fingerprint=found.layout_fingerprint,
            matches=found.matches,
            matches_limited=found.limited,
            library=found.library,
        )

    def drafted(self, db: Session, table: Sheet, proposal: Proposal) -> SourceFileInspection:
        container = table.container
        rows = container.header_rows if isinstance(container, WorkbookContainer) else 1
        found = self.matched(db, table, proposal)
        resolver = MetricResolver(db)
        resolved = None
        if self.row.original_name.lower().endswith(".csv"):
            resolved = any(
                resolver.resolve(cell).metric is not None
                for cell in table.header
                if not TIME_HOURS_HEADER.search(cell) and not TIMESTAMP_HEADER.search(cell)
            )
        return SourceFileInspection(
            id=self.row.id,
            sha256=self.row.sha256,
            container=container,
            header_row=None if table.header_index < 0 else table.header_index + 2 - rows,
            sheets=self.sheets,
            groups=self.groups,
            sample=_sample(table),
            vessels=_vessels(table),
            suggested_profile_name=available_name(
                db, self.row.workspace_id, Path(self.row.original_name).stem
            ),
            proposal=ProposalRead.model_validate(proposal, from_attributes=True),
            has_resolved_metric=resolved,
            channels=_candidates(db, resolver, _channels(table, proposal)),
            refusal=None,
            layout_fingerprint=found.layout_fingerprint,
            matches=found.matches,
            matches_limited=found.limited,
            library=found.library,
        )


def _no_sheets(sheet: str) -> LayoutRefusal:
    return LayoutRefusal(
        LAYOUT_SHEET_NOT_FOUND,
        f"A delimited file has no sheet named {echo(sheet)!r}",
        {"sheet": echo(sheet), "sheets": [], "sheet_count": 0},
    )


def inspect_staged_file(
    db: Session,
    row: StagedSourceFile,
    path: Path,
    sheet: str | None = None,
    header_row: int | None = None,
    stop: Event | None = None,
) -> SourceFileInspection:
    """Return a staged file's table, its draft profile, its matches and metric suggestions.

    Nothing is applied: each channel's candidates are suggestions, and the profiles the
    file matches are listed for a person to choose from. A workbook lists its sheets and
    their tables; ``sheet`` and the one-based ``header_row`` draft from another table
    than the proposer's, and leave exact matching as it is. A name no profile reads, or
    bytes the proposer finds no table in, come back with the refusal in place of the
    draft, and with the profiles the bytes match exactly.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over its container's byte
            bound.
        LayoutRefusal: ``layout_sheet_not_found`` when ``sheet`` names no worksheet,
            ``layout_header_row_out_of_range`` when ``header_row`` is blank or past the
            table's rows.
    """
    inspected = _Inspected(row)
    name = row.original_name.lower()
    try:
        if name.endswith(WORKBOOK_EXTENSIONS):
            admit_size(row, "workbook")
            data = path.read_bytes()
            survey = survey_workbook(data, sheet, stop=stop)
            inspected.sheets = [_sheet_read(found) for found in survey.sheets]
            inspected.groups = survey.groups()
            inspected.data, inspected.survey = data, survey
            draft = propose_workbook(data, survey, sheet, header_row)
            return inspected.drafted(db, draft.table, draft.proposal)
        if not name.endswith(DELIMITED_EXTENSIONS):
            raise LayoutRefusal(
                LAYOUT_CONTAINER_MISMATCH,
                f"Only {', '.join(_INSPECTED)} files are inspected",
                {"extensions": list(_INSPECTED)},
            )
        if sheet is not None:
            raise _no_sheets(sheet)
        admit_size(row, "delimited")
        inspected.data = path.read_bytes()
        table = read_sheet(inspected.data, header_row, draft=True, stop=stop)
        result = inspected.drafted(db, table, propose_sheet(table))
        if (
            name.endswith(".csv")
            and table.header_index == 0
            and not isinstance(table.container, WorkbookContainer)
            and table.container.delimiter == "comma"
            and table.container.encoding == "utf-8"
        ):
            if header_has_assay_columns({cell.strip().lower() for cell in table.header}):
                try:
                    parse_assay_csv(
                        str(path),
                        current_interpretation("assay", "UTC"),
                        expected_checksum=row.sha256,
                    )
                except AssayCSVError:
                    pass
                else:
                    result.accepted_readers.append("assay")
            if any(
                TIME_HOURS_HEADER.search(cell) or TIMESTAMP_HEADER.search(cell)
                for cell in table.header
            ):
                parsed = CSVProcessor(
                    interpretation=current_interpretation("timeseries", "UTC")
                ).parse_to_raw(str(path), expected_checksum=row.sha256, inspect_only=True)
                if parsed["success"] and parsed["raw_records"]:
                    result.accepted_readers.append("timeseries")
        return result
    except LayoutRefusal as exc:
        if exc.code in CHOICE_REFUSALS:
            raise
        return inspected.refused(db, exc)


def staged_matches(
    db: Session, row: StagedSourceFile, stream: IO[bytes], *, origin: InboxOrigin | None = None
) -> FileMatches:
    """Return what :func:`inspect_staged_file` finds a file to stage matches, and its tables.

    Staging runs inside the upload transaction. Keep its eager matching bounded
    independently of the complete inspection a worker performs.
    """
    name = row.original_name.lower()
    limit = (3 if name.endswith(WORKBOOK_EXTENSIONS) else 5) * 1024 * 1024
    large = row.size_bytes > limit
    # A large arrival still needs its folder and header hints before worker inspection.
    data = stream.read(FILE_KIND_SAMPLE_BYTES if large else limit + 1)
    inspected = _Inspected(row)
    draft: Sheet | None = None
    try:
        if not large and name.endswith(WORKBOOK_EXTENSIONS):
            survey = survey_workbook(data, None)
            inspected.data, inspected.survey = data, survey
            draft = propose_workbook(data, survey, None, None).table
        elif name.endswith(DELIMITED_EXTENSIONS) and (not large or origin is None):
            # Match manual uploads on complete sample lines. The worker checks the full file.
            inspected.data = data.rpartition(b"\n")[0] if large else data
            draft = read_sheet(inspected.data, draft=True)
    except LayoutRefusal:
        draft = None
    found = inspected.matched(db, draft, staging=origin is None)
    if origin is not None:
        header = (
            infer_upload(data[:FILE_KIND_SAMPLE_BYTES]) if name.endswith((".txt", ".csv")) else None
        )
        exact = [m.profile.name for m in found.matches if m.kind == "exact"]
        exact = exact or [m.name for m in found.library if m.exact]
        layout = exact[0] if len(exact) == 1 else None
        plain = header.file_kind if header and name.endswith(".csv") else None
        row.inbox = InboxReading(
            **origin.model_dump(),
            layout=layout,
            file_kind=plain,
            reader=header.reader if header else None,
            suggestion=header.suggestion if header else None,
        ).model_dump()
    if inspected.data is None or inspected.survey is None:
        return found
    return replace(found, tables=found.tables | surveyed_tables(inspected.survey))


def series_listing(
    row: StagedSourceFile,
    path: Path,
    profile: LayoutProfile,
    read: list[str] | None,
    stop: Event,
    timezone: str | None = None,
) -> SourceFileSeriesRead:
    """Return a staged file's series in file order, or the refusal ingestion would record.

    Raises:
        Refusal: ``preview_bound_exceeded`` when the file is over the preview's byte bound
            for its container.
    """
    try:
        admit_size(row, profile.container.kind)
        found = list_series(
            path.read_bytes(),
            profile,
            read or (),
            stop=stop,
            uploaded_at=row.created_at if read is not None else None,
            timezone=timezone,
        )
    except LayoutRefusal as exc:
        if read is not None:
            raise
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
