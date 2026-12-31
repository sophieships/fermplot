"""The source profiles a staged file matches: each live profile's latest approved revision."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cache
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.layout_profile import (
    Adaptation,
    DelimitedContainer,
    Known,
    Proposal,
    Sheet,
    Survey,
    WorkbookContainer,
    draft_signature,
    fingerprint_layout,
    kept_rules,
    match,
    quality_signal,
    read_file,
    signature,
)
from app.kernel.refusals import Refusal
from app.models.domain import (
    SourceProfile,
    SourceProfileRevision,
    SourceProfileRevisionState,
    StagedSourceFile,
)
from app.schemas.source_profile_matches import (
    LibraryMatchRead,
    SourceProfileMatchRead,
    SourceProfileReference,
    SourceProfileRevisionDraft,
    SourceProfileRevisionRef,
)
from app.services import profile_library
from app.services.channel_rules import revision_rules
from app.services.source_profile_tables import requires_series_review, revision_layout
from app.services.source_profiles import revision_sample_order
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
        matches: Exact matches and tables needing series review, then partial matches.
        limited: True when more profiles were left out than ``MATCHED_REVISIONS`` allows.
        tables: The table each exact match reads, and a delimited file's drafted table.
            Staging adds each table a workbook's sheets were surveyed to hold.
    """

    layout_fingerprint: str | None
    matches: list[SourceProfileMatchRead]
    limited: bool
    tables: frozenset[TableLayout] = frozenset()
    library: list[LibraryMatchRead] = field(default_factory=list)


@cache
def library_layouts(kind: str) -> tuple[Known[str], ...]:
    """Use the shipped examples for units and grouped headers absent from the profile."""
    known = []
    for item in profile_library.entries():
        layout = item.profile.layout
        if layout.container.kind == kind:
            table = read_file((item.directory / item.entry.skeleton).read_bytes(), layout)
            found = signature(layout, table.units, table.header_groups())
            known.append(Known(item.id, layout, fingerprint_layout(found)))
    return tuple(known)


def _library_matches(
    db: Session,
    row: StagedSourceFile,
    kind: str,
    data: bytes,
    survey: Survey | None,
    draft: Sheet | None,
    proposal: Proposal | None,
) -> list[LibraryMatchRead]:
    found = match(data, library_layouts(kind), survey=survey, draft=draft, proposal=proposal)
    reads = []
    for key in [*found.exact, *found.partial]:
        item = profile_library.entry(key)
        adapted = found.partial.get(key)
        layout = item.profile.layout if adapted is None else adapted.layout
        changes = []
        if adapted:
            changes = [
                *adapted.time_unit_changes,
                *(f"New column {name}" for name in adapted.new),
                *(f"Missing column {name}" for name in adapted.absent),
            ]
        body = None
        if layout is not None:
            try:
                rules = profile_library.resolve_rules(db, item)
            except Refusal as exc:
                if (
                    not isinstance(exc.detail, dict)
                    or exc.detail.get("code") != profile_library.RULES_UNRESOLVED
                ):
                    raise
                changes.append(
                    "The catalog lacks a required metric or unit. Review the columns manually."
                )
            else:
                if adapted:
                    rules = kept_rules(item.profile.layout, rules, adapted.known)
                body = SourceProfileRevisionDraft(
                    source_file_id=row.id,
                    timezone=None,
                    layout=layout.model_dump(mode="json"),
                    channels=rules,
                    sample_order=None,
                )
        reads.append(
            LibraryMatchRead(
                id=key,
                name=item.entry.name,
                exact=adapted is None,
                draft=body,
                changes=changes,
                choose_series=bool(
                    layout and layout.positions("series_key") and layout.series is None
                ),
            )
        )
    return reads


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
        .ext(distinct_on(SourceProfileRevision.profile_id))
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
    rules = revision_rules(revision)
    if adapted.new or adapted.absent:
        rules = kept_rules(revision_layout(revision), rules, adapted.known)
    return SourceProfileRevisionDraft(
        source_file_id=row.id,
        timezone=revision.example_timezone,
        layout=adapted.layout.model_dump(mode="json"),
        channels=rules,
        sample_order=revision_sample_order(revision),
    )


def _sheet(container: DelimitedContainer | WorkbookContainer) -> str | None:
    return container.sheet if isinstance(container, WorkbookContainer) else None


def surveyed_tables(survey: Survey) -> frozenset[TableLayout]:
    """Return each table a workbook's sheets were surveyed to hold, by sheet and fingerprint."""
    tables: set[TableLayout] = set()
    for sheet in survey.sheets:
        for candidate in sheet.candidates:
            if candidate.review_quality:
                continue
            container = WorkbookContainer(
                kind="workbook", sheet=sheet.name, header_rows=candidate.header_rows
            )
            found = draft_signature(
                container,
                candidate.header,
                candidate.unit_cells,
                candidate.groups,
                across=candidate.across,
            )
            tables.add(TableLayout(sheet.name, fingerprint_layout(found)))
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
    staging: bool = False,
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
        TableLayout(_sheet(layouts[key].container), fingerprint_layout(found.exact[key]))
        for key in exact
    }
    reads = []
    for key in [*exact, *_by_name(found.partial, reviewed)]:
        layout = layouts[key]
        adapted = found.partial.get(key)
        candidate = layout if adapted is None else adapted.layout
        review = (
            candidate is not None
            and (adapted is not None or row.sha256 != reviewed[key].revision.example_sha256)
            and requires_series_review(candidate)
        )
        if review and adapted is None:
            adapted = Adaptation(layout.read_header(), (), (), layout)
        reads.append(
            SourceProfileMatchRead(
                kind="series_review" if review else "partial" if adapted else "exact",
                profile=reviewed[key].reference(),
                sheet=_sheet(layout.container),
                known=list(adapted.known if adapted else found.exact[key]["header"]),
                new=list(adapted.new) if adapted else [],
                absent=list(adapted.absent) if adapted else [],
                time_unit_changes=list(adapted.time_unit_changes) if adapted else [],
                next_revision=_next_revision(row, reviewed[key], adapted) if adapted else None,
            )
        )
    drafted = None
    if draft is not None and not quality_signal(draft.header, (row for _, row in draft.all_rows())):
        drafted = fingerprint_layout(
            draft_signature(
                draft.container,
                draft.header,
                draft.units,
                draft.groups,
                across=draft.across is not None,
            )
        )
    if survey is None and drafted is not None:
        tables.add(TableLayout(None, drafted))
    layout_fingerprint = fingerprint_layout(found.exact[exact[0]]) if exact else drafted
    library = [] if staging else _library_matches(db, row, kind, data, survey, draft, proposal)
    return FileMatches(layout_fingerprint, reads, limited, frozenset(tables), library)
