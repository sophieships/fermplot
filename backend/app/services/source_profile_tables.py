"""Find and record exact table matches for a newly approved source profile revision."""

import json
import re
from collections import Counter
from pathlib import Path
from uuid import UUID

from sqlalchemy import ARRAY, ColumnElement, Select, Uuid, any_, literal, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import statement_time
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile import (
    LayoutProfile,
    WorkbookContainer,
    admit_name,
    fingerprint_layout,
    parse_profile,
    read_file,
    signature,
    unreviewed_quality,
)
from app.models.domain import SourceProfileRevision, StagedSourceFile, StagedSourceFileLayout
from app.services.command_receipts import CommandContext
from app.services.jobs import NewJob, enqueue
from app.services.profile_library import entry
from app.services.source_file_preview import PREVIEW_BYTES
from app.services.upload_storage import resolve_upload_path

STAGED_TABLES_KIND = "source_profile_tables"


def revision_layout(revision: SourceProfileRevision) -> LayoutProfile:
    """Return the layout profile a revision's body holds."""
    return parse_profile(canonical_bytes(json.loads(revision.body)["layout"], UTF8_COMPACT))


def _repeated_measurements(layout: LayoutProfile, headers: tuple[str, ...]) -> bool:
    counts = Counter(headers)
    measured = layout.positions("value") + layout.positions("analyte")
    return any(counts[headers[position]] > 1 for position in measured)


def unreviewed_block(layout: LayoutProfile, selected: set[str]) -> bool:
    """Blocks share column assignments, including moves made for the reviewed block."""
    if layout.blocks is None:
        return False
    reviewed = layout.read_block()
    reviewed_has_repeats = _repeated_measurements(layout, layout.read_header())
    return any(
        block.label in selected
        and block != reviewed
        and (
            reviewed_has_repeats
            or _repeated_measurements(layout, block.header or layout.header.find)
        )
        for block in layout.blocks.read
    )


def requires_series_review(layout: LayoutProfile) -> bool:
    """Return whether a different file needs its own approved column assignments."""
    if layout.header.unnamed or layout.quality is not None:
        return True
    headers = layout.read_header()
    if _repeated_measurements(layout, headers):
        return True
    labels = layout.labels()
    if not labels:
        return False

    # DASGIP abbreviates vessel IDs on its dry-weight channels. Only the checked
    # layout establishes which vessel owns each abbreviation.
    checked = entry("dasgip-53-columns").profile.layout
    if layout == checked.model_copy(update={"series": layout.series}):
        return False
    names = set(labels.values())
    for position, label in labels.items():
        header = re.sub(r"\[[^][]*\]|\([^()]*\)", " ", headers[position])
        tokens = re.findall(r"[\w.-]+", header)
        if names.intersection(tokens) != {label}:
            return True
    return False


def reviewed_files(revision: SourceProfileRevision, layout: LayoutProfile) -> ColumnElement[bool]:
    """Restrict a positional match to the reviewed bytes, even on tables indexed earlier."""
    if requires_series_review(layout):
        return StagedSourceFile.sha256 == revision.example_sha256
    return true()


def queue_approved_tables(db: Session, context: CommandContext, revision_id: UUID) -> None:
    """Queue the scan on the approval's transaction and receipt."""
    revision = str(revision_id)
    enqueue(
        db,
        context,
        NewJob(
            kind=STAGED_TABLES_KIND,
            max_attempts=FAMILY_POLICIES[STAGED_TABLES_KIND].max_attempts,
            payload={"revision_id": revision},
            dedupe_key=revision,
        ),
    )


def eligible_files(workspace_id: UUID, layout: LayoutProfile) -> Select[StagedSourceFile]:
    """Select unexpired workspace files within the layout's preview byte limit."""
    return select(StagedSourceFile).where(
        StagedSourceFile.workspace_id == workspace_id,
        StagedSourceFile.expires_at > statement_time(),
        StagedSourceFile.size_bytes <= PREVIEW_BYTES[layout.container.kind],
    )


def read_candidate(
    db: Session,
    eligible: Select[StagedSourceFile],
    file_id: UUID,
    root: Path,
    layout: LayoutProfile,
) -> bytes | None:
    """Read bounded bytes while a concurrent promotion or expiry cannot remove the file."""
    row = db.scalar(
        eligible.where(StagedSourceFile.id == file_id).with_for_update(read=True, key_share=True)
    )
    if row is None:
        return None
    admit_name(row.original_name, layout)
    limit = PREVIEW_BYTES[layout.container.kind]
    with resolve_upload_path(row.file_path, storage_root=root).open("rb") as handle:
        data = handle.read(limit + 1)
    return data if len(data) <= limit else None


def reads_table(data: bytes, layout: LayoutProfile, reviewed: str) -> bool:
    """Compare the approved layout's read of the file to its reviewed fingerprint."""
    table = read_file(data, layout)
    return fingerprint_layout(
        signature(layout, table.units, table.header_groups())
    ) == reviewed and not unreviewed_quality(layout, table)


def record_approved_tables(
    db: Session, workspace_id: UUID, layout: LayoutProfile, reviewed: str, matches: list[UUID]
) -> None:
    """Add an exact table record for each match that is still staged and unexpired."""
    container = layout.container
    sheet = container.sheet if isinstance(container, WorkbookContainer) else None
    rows = (
        eligible_files(workspace_id, layout)
        .with_only_columns(
            StagedSourceFile.id, StagedSourceFile.workspace_id, literal(sheet), literal(reviewed)
        )
        .where(StagedSourceFile.id == any_(literal(matches, ARRAY(Uuid))))
        .order_by(StagedSourceFile.id)
        .with_for_update(read=True, key_share=True)
    )
    db.execute(
        insert(StagedSourceFileLayout)
        .from_select(["staged_source_file_id", "workspace_id", "sheet", "layout_fingerprint"], rows)
        .on_conflict_do_nothing()
    )
