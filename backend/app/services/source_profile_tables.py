"""Find and record exact table matches for a newly approved source profile revision."""

from pathlib import Path
from uuid import UUID

from sqlalchemy import ARRAY, Select, Uuid, any_, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.clock import statement_time
from app.core.layout_profile.admission import admit_name
from app.core.layout_profile.executor import read_file
from app.core.layout_profile.fingerprint import fingerprint, signature
from app.core.layout_profile.grammar import LayoutProfile, WorkbookContainer
from app.models.domain import StagedSourceFile, StagedSourceFileLayout
from app.services.command_receipts import CommandContext
from app.services.jobs import NewJob, enqueue
from app.services.source_file_preview import PREVIEW_BYTES
from app.services.upload_storage import resolve_upload_path

STAGED_TABLES_KIND = "source_profile_tables"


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


def eligible_files(workspace_id: UUID, layout: LayoutProfile) -> Select[tuple[StagedSourceFile]]:
    """Select unexpired workspace files within the layout's preview byte limit."""
    return select(StagedSourceFile).where(
        StagedSourceFile.workspace_id == workspace_id,
        StagedSourceFile.expires_at > statement_time(),
        StagedSourceFile.size_bytes <= PREVIEW_BYTES[layout.container.kind],
    )


def read_candidate(
    db: Session,
    eligible: Select[tuple[StagedSourceFile]],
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
    return fingerprint(signature(layout, table.units, table.header_groups())) == reviewed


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
