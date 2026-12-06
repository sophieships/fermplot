"""The source profiles a staged file matches: each live profile's latest approved revision."""

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.layout_profile.adaptation import Adaptation, kept_rules
from app.core.layout_profile.fingerprint import draft_signature, fingerprint
from app.core.layout_profile.grammar import DelimitedContainer, WorkbookContainer
from app.core.layout_profile.matching import Known, match
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.workbook_survey import SheetCells, Survey
from app.core.layout_profile.xlsx_grid import read_grid
from app.models.domain import (
    SourceProfile,
    SourceProfileRevision,
    SourceProfileRevisionState,
    StagedSourceFile,
)
from app.schemas.source_profile_matches import (
    SourceProfileMatchRead,
    SourceProfileReference,
    SourceProfileRevisionDraft,
    SourceProfileRevisionRef,
)
from app.services.channel_rules import revision_rules
from app.services.source_profiles import revision_layout, revision_sample_order
from app.services.staged_source_files import TableLayout

MATCHED_REVISIONS = 64


@dataclass(frozen=True)
class Reviewed:
    """A live profile and its latest approved revision, which has a layout fingerprint."""

    profile: SourceProfile
    revision: SourceProfileRevision
    fingerprint: str

    def reference(self) -> SourceProfileReference:
        """Name the profile and the revision."""
        return SourceProfileReference(
            id=self.profile.id,
            name=self.profile.name,
            revision=SourceProfileRevisionRef(
                id=self.revision.id, revision_number=self.revision.revision_number
            ),
        )


@dataclass(frozen=True)
class FileMatches:
    """The profiles a staged file matches, and the fingerprint of its layout.

    Attributes:
        layout_fingerprint: The fingerprint of the first exact match, else of the drafted
            table; absent when there is neither.
        matches: Exact matches, then partial ones, each by profile name.
        limited: True when more profiles were left out than ``MATCHED_REVISIONS`` allows.
        tables: The table each exact match reads, and a delimited file's drafted table.
            Staging adds each table a workbook's sheets were surveyed to hold.
    """

    layout_fingerprint: str | None
    matches: list[SourceProfileMatchRead]
    limited: bool
    tables: frozenset[TableLayout] = frozenset()


def reviewed_revisions(db: Session, workspace_id: UUID, kind: str) -> tuple[list[Reviewed], bool]:
    """Return the latest approved revision of each live profile a file of ``kind`` may match.

    A profile whose latest approved revision has no fingerprint is left out. The most
    recently approved come first, at most ``MATCHED_REVISIONS`` of them; the flag says
    whether more were left out.
    """
    latest = (
        select(SourceProfileRevision.id)
        .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
        .where(
            SourceProfile.workspace_id == workspace_id,
            SourceProfile.retired_at.is_(None),
            SourceProfileRevision.state == SourceProfileRevisionState.APPROVED,
        )
        .order_by(SourceProfileRevision.profile_id, SourceProfileRevision.revision_number.desc())
        .distinct(SourceProfileRevision.profile_id)
    )
    rows = db.execute(
        select(SourceProfile, SourceProfileRevision, SourceProfileRevision.layout_fingerprint)
        .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
        .where(
            SourceProfileRevision.id.in_(latest),
            SourceProfileRevision.layout_fingerprint.is_not(None),
            SourceProfileRevision.layout_signature["container"]["kind"].astext == kind,
        )
        .order_by(SourceProfileRevision.decided_at.desc(), SourceProfileRevision.id)
        .limit(MATCHED_REVISIONS + 1)
    ).all()
    reviewed = [Reviewed(profile, revision, str(found)) for profile, revision, found in rows]
    return reviewed[:MATCHED_REVISIONS], len(reviewed) > MATCHED_REVISIONS


def _next_revision(
    row: StagedSourceFile, reviewed: Reviewed, adapted: Adaptation
) -> SourceProfileRevisionDraft | None:
    if adapted.layout is None:
        return None
    revision = reviewed.revision
    rules = kept_rules(revision_layout(revision), revision_rules(revision), adapted.known)
    return SourceProfileRevisionDraft(
        source_file_id=row.id,
        timezone=revision.example_timezone,
        layout=adapted.layout.model_dump(mode="json"),
        channels=rules,
        sample_order=revision_sample_order(revision),
    )


def _sheet(container: DelimitedContainer | WorkbookContainer) -> str | None:
    return container.sheet if isinstance(container, WorkbookContainer) else None


def surveyed_tables(data: bytes, survey: Survey) -> frozenset[TableLayout]:
    """Return each table a workbook's sheets were surveyed to hold, by sheet and fingerprint."""
    tables: set[TableLayout] = set()
    for sheet in survey.sheets:
        cells: SheetCells | None = None
        for candidate in sheet.candidates:
            groups = None
            if candidate.header_rows == 2:
                cells = cells or SheetCells(read_grid(data, sheet.name)[1])
                groups = cells.groups(candidate.header_row, candidate.left, candidate.right)
            container = WorkbookContainer(
                kind="workbook", sheet=sheet.name, header_rows=candidate.header_rows
            )
            found = draft_signature(container, candidate.header, candidate.unit_cells, groups)
            tables.add(TableLayout(sheet.name, fingerprint(found)))
    return frozenset(tables)


def _by_name(keys: Iterable[UUID], reviewed: dict[UUID, Reviewed]) -> list[UUID]:
    return sorted(keys, key=lambda key: (reviewed[key].profile.name, str(reviewed[key].profile.id)))


def match_staged_file(
    db: Session,
    row: StagedSourceFile,
    kind: str,
    data: bytes,
    *,
    survey: Survey | None = None,
    draft: Sheet | None = None,
    proposal: Proposal | None = None,
) -> FileMatches:
    """Return the live profiles whose latest approved revision a staged file matches.

    Nothing is chosen: two exact matches are both listed, and a person picks the one an
    upload names. Exact matching needs only the bytes and a workbook's ``survey``; a
    partial match needs the drafted table and its ``proposal``.
    """
    listed, limited = reviewed_revisions(db, row.workspace_id, kind)
    reviewed = {item.revision.id: item for item in listed}
    known = [
        Known(item.revision.id, revision_layout(item.revision), item.fingerprint) for item in listed
    ]
    found = match(data, known, survey=survey, draft=draft, proposal=proposal)
    exact = _by_name(found.exact, reviewed)
    layouts = {item.key: item.layout for item in known}
    tables = {
        TableLayout(_sheet(layouts[key].container), fingerprint(found.exact[key])) for key in exact
    }
    reads = [
        SourceProfileMatchRead(
            kind="exact",
            profile=reviewed[key].reference(),
            sheet=_sheet(layouts[key].container),
            known=list(found.exact[key]["header"]),
            new=[],
            absent=[],
            next_revision=None,
        )
        for key in exact
    ]
    reads.extend(
        SourceProfileMatchRead(
            kind="partial",
            profile=reviewed[key].reference(),
            sheet=_sheet(layouts[key].container),
            known=list(found.partial[key].known),
            new=list(found.partial[key].new),
            absent=list(found.partial[key].absent),
            next_revision=_next_revision(row, reviewed[key], found.partial[key]),
        )
        for key in _by_name(found.partial, reviewed)
    )
    drafted = None
    if draft is not None:
        drafted = fingerprint(
            draft_signature(draft.container, draft.header, draft.units, draft.groups)
        )
    if survey is None and drafted is not None:
        tables.add(TableLayout(None, drafted))
    layout_fingerprint = fingerprint(found.exact[exact[0]]) if exact else drafted
    return FileMatches(layout_fingerprint, reads, limited, frozenset(tables))
