"""Inspecting a staged file without writing: its table, a draft profile and metric suggestions."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import IO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.layout_profile.admission import DELIMITED_EXTENSIONS, WORKBOOK_EXTENSIONS
from app.core.layout_profile.grammar import WorkbookContainer
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.refusal import (
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_SHEET_NOT_FOUND,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.sniff import Sheet, read_sheet
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import SheetSurvey, Survey, survey_workbook
from app.core.layout_profile.xlsx_sheet import column_letters
from app.kernel.refusals import Refusal
from app.models.domain import StagedSourceFile, Unit
from app.schemas.source_files import (
    ChannelCandidatesRead,
    MetricCandidateRead,
    ProposalRead,
    SampleRowRead,
    SheetRead,
    SourceFileInspection,
    TableRead,
)
from app.services.metric_resolver import MetricResolver
from app.services.profile_matching import FileMatches, match_staged_file, surveyed_tables
from app.services.source_file_preview import (
    PREVIEW_BYTES,
    admit_size,
    metric_ref,
    refusal_read,
    unit_ref,
)

SAMPLE_ROWS = 20
CANDIDATES = 5
CANDIDATE_CHANNELS = 256
CHOICE_REFUSALS = frozenset({LAYOUT_SHEET_NOT_FOUND, LAYOUT_HEADER_ROW_OUT_OF_RANGE})
_INSPECTED = (*DELIMITED_EXTENSIONS, *WORKBOOK_EXTENSIONS)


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
        self, db: Session, draft: Sheet | None = None, proposal: Proposal | None = None
    ) -> FileMatches:
        if self.data is None:
            return FileMatches(None, [], False)
        kind = "delimited" if self.survey is None else "workbook"
        return match_staged_file(
            db, self.row, kind, self.data, survey=self.survey, draft=draft, proposal=proposal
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
        )

    def drafted(self, db: Session, table: Sheet, proposal: Proposal) -> SourceFileInspection:
        container = table.container
        rows = container.header_rows if isinstance(container, WorkbookContainer) else 1
        found = self.matched(db, table, proposal)
        return SourceFileInspection(
            id=self.row.id,
            sha256=self.row.sha256,
            container=container,
            header_row=table.header_index + 2 - rows,
            sheets=self.sheets,
            groups=self.groups,
            sample=_sample(table),
            proposal=ProposalRead.model_validate(proposal, from_attributes=True),
            channels=_candidates(db, _channels(table, proposal)),
            refusal=None,
            layout_fingerprint=found.layout_fingerprint,
            matches=found.matches,
            matches_limited=found.limited,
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
            survey = survey_workbook(data, sheet)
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
        table = read_sheet(inspected.data, header_row)
        return inspected.drafted(db, table, propose_sheet(table))
    except LayoutRefusal as exc:
        if exc.code in CHOICE_REFUSALS:
            raise
        return inspected.refused(db, exc)


def staged_matches(db: Session, row: StagedSourceFile, stream: IO[bytes]) -> FileMatches:
    """Return what :func:`inspect_staged_file` finds a file to stage matches, and its tables.

    ``row`` names the file and its workspace and is never written. At most the preview
    bound's bytes are read from ``stream``, so a file past it, or of a name no profile
    reads, has no fingerprint and no table.
    """
    data = stream.read(max(PREVIEW_BYTES.values()) + 1)
    row.size_bytes = len(data)
    inspected = _Inspected(row)
    name = row.original_name.lower()
    draft: Sheet | None = None
    try:
        if name.endswith(WORKBOOK_EXTENSIONS):
            admit_size(row, "workbook")
            survey = survey_workbook(data, None)
            inspected.data, inspected.survey = data, survey
            draft = propose_workbook(data, survey, None, None).table
        elif name.endswith(DELIMITED_EXTENSIONS):
            admit_size(row, "delimited")
            inspected.data = data
            draft = read_sheet(data, None)
    except (LayoutRefusal, Refusal):
        draft = None
    found = inspected.matched(db, draft)
    if inspected.data is None or inspected.survey is None:
        return found
    return replace(found, tables=found.tables | surveyed_tables(inspected.data, inspected.survey))
